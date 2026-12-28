// CFT LoRA 选择器弹窗。供 cft_lora_stack.js 调用：openPicker({ current, onApply, onExpand })
// 数据来自本插件注册的 /cft/loras（同源），搜索/筛选/排序全在前端做（405 条量级无压力）。
// app 三级向上（见 cft_lora_stack.js 头注释——两级向上在此布局会 404）。
//
// v0.6.0 卡片交互改造（对齐设计稿 cft-picker-v6-actions / v6b-preview）：
//   ① 卡片去悬浮按钮：操作收进 hover 大预览面板 / 右键菜单；卡片 hover 显现 15px 迷你 ℹ；
//      双击卡片打开详情侧栏（单击延时 250ms 选中，dblclick 取消单击定时器）。
//   ② hover 迷你 ℹ 300ms → 660×500 大预览面板（视口 clamp）：左栏主图+缩略条（/cft/preview k 模式），
//      右栏元信息+触发词点复制+模型说明滚动区（/cft/detail 按需拉取，模块级缓存 promise 去重，
//      同一模型第二次开秒开）；底部三按钮（详情侧栏 / 📂 文件夹 / 📋 复制触发词）。
//      面板可移入（leave 150ms 才关）、Esc 关、视口右缘翻左侧、滚轮不透传。
//   ③ 右键卡片自绘菜单：详情 / 📂 / 复制触发词（有才显示）/ 复制文件名；点外部关闭。
//   ④ 明确反馈：ℹ 点击 → 卡片蓝描边 + 侧栏滑入 180ms（展开/收回都过渡）+ 弹窗宽度过渡
//      （拖拽把手改 inline width 时临时禁用 transition）；📂 成败都有 toast
//      （「已在资源管理器打开」/「桌面端未运行」——顺带修掉旧版 reveal 漏 b64 编码的隐性 bug）。
import { app } from "../../../scripts/app.js";
import { clampPanelSize, computePanelPosition, clampCtxMenu, createDetailCache, nameB64,
  sortByRecent, stepGridIndex }
  from "./cft_picker_logic.js";
import { openTestRun } from "./cft_testrun.js";

let DATA = null;            // { ok, desktop, items: [...] }
let DATA_AT = 0;
const DATA_TTL = 30000;

// 「最近使用」只记名字（localStorage），用于排序；不写盘、不影响工作流
const RECENT_KEY = "cftpk_recent";
let RECENT = loadRecent();
function loadRecent() {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    return Array.isArray(v) ? v.filter(x => typeof x === "string") : [];
  } catch { return []; }
}
function rememberRecent(names) {
  const list = (names || []).map(x => String(x || "").replace(/\\/g, "/")).filter(Boolean);
  if (!list.length) return;
  RECENT = list.concat(RECENT.filter(n => !list.includes(n))).slice(0, 200);
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(RECENT)); } catch { }
}

let overlay = null;
let escHandler = null;
let kbHandler = null;

const ACCENT = "#e05252";

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

const CSS = `
.cftpk-back { position: fixed; inset: 0; z-index: 99999; background: rgba(0,0,0,.45);
  display: flex; align-items: center; justify-content: center;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px; }
.cftpk { width: min(780px, 94vw); height: min(640px, 86vh); display: flex; flex-direction: column; position: relative;
  background: var(--cftpk-bg, var(--comfy-menu-bg, #1f1f23));
  color: var(--cftpk-fg, var(--fg-color, #e8e8ec));
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 11px; box-shadow: 0 18px 50px rgba(0,0,0,.5); overflow: hidden; }
.cftpk * { box-sizing: border-box; }
.cftpk-head { display: flex; align-items: baseline; gap: 10px; padding: 12px 16px 8px; }
.cftpk-title { font-weight: 600; font-size: 14px; }
.cftpk-sub { font-size: 11.5px; opacity: .6; }
.cftpk-x { margin-left: auto; cursor: pointer; opacity: .6; font-size: 16px; padding: 2px 6px; border-radius: 4px; }
.cftpk-x:hover { opacity: 1; background: rgba(128,128,128,.2); }
.cftpk-search { margin: 0 16px 9px; display: flex; align-items: center; gap: 8px;
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31));
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 7px; padding: 6px 10px; }
.cftpk-search input { flex: 1; background: transparent; border: none; outline: none;
  color: inherit; font-size: 12.5px; }
.cftpk-filters { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 0 16px 9px; }
.cftpk-fchip { font-size: 11px; padding: 3.5px 10px; border-radius: 20px; cursor: pointer;
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  background: transparent; color: inherit; opacity: .75; white-space: nowrap; }
.cftpk-fchip:hover { opacity: 1; border-color: ${ACCENT}; }
.cftpk-fchip.on { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; opacity: 1; }
.cftpk-fchip .n { opacity: .65; }
.cftpk-sort { margin-left: auto; font-size: 11px; padding: 4px 6px; border-radius: 6px; outline: none;
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); color: inherit;
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); }
.cftpk-grid { flex: 1; overflow-y: auto; padding: 2px 16px 10px; display: grid; gap: 9px;
  grid-template-columns: repeat(auto-fill, minmax(var(--cftpk-cw, 145px), 1fr)); align-content: start;
  /* ComfyUI 宿主环境下 auto 行会被算成 2px（内容贡献被判 0），显式按内容定行高 */
  grid-auto-rows: max-content; }
.cftpk-body { flex: 1; display: flex; min-height: 0; border-top: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); }
.cftpk.with-detail { width: min(1080px, 96vw); }
.cftpk-aside { display: none; width: 380px; flex: none; border-left: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); overflow: hidden; }
.cftpk.with-detail .cftpk-aside { display: flex; flex-direction: column; }
.cftpk-ah { display: flex; align-items: center; gap: 6px; padding: 10px 12px 6px; }
.cftpk-an { font-weight: 600; font-size: 13px; flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftpk-ax { cursor: pointer; opacity: .6; font-size: 14px; padding: 2px 6px; border-radius: 4px; }
.cftpk-ax:hover { opacity: 1; background: rgba(128,128,128,.2); }
.cftpk-hero { margin: 4px 12px; border-radius: 8px; overflow: hidden; background: #17171a;
  min-height: 150px; display: flex; align-items: center; justify-content: center;
  font-size: 30px; font-weight: 600; color: rgba(255,255,255,.8); position: relative; }
.cftpk-hero img { width: 100%; display: block; }
.cftpk-hero .idx { position: absolute; bottom: 6px; right: 8px; font-size: 10px;
  background: rgba(0,0,0,.6); padding: 1px 7px; border-radius: 8px; }
.cftpk-thumbs { display: flex; gap: 6px; padding: 0 12px 8px; overflow-x: auto; }
.cftpk-thumbs img { width: 56px; height: 42px; object-fit: cover; border-radius: 4px;
  border: 1.5px solid transparent; flex: none; cursor: pointer; background: #17171a; }
.cftpk-thumbs img.cur { border-color: ${ACCENT}; }
.cftpk-meta { padding: 2px 12px 8px; font-size: 11.5px; display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; }
.cftpk-meta .k { opacity: .5; }
.cftpk-meta .a { color: #7db4e0; text-decoration: none; }
.cftpk-sec { padding: 4px 12px 8px; }
.cftpk-sec .sk { font-size: 10.5px; opacity: .5; margin-bottom: 4px; }
.cftpk-wword { display: inline-block; font-size: 11px; background: rgba(224,82,82,.16);
  border: 1px solid rgba(224,82,82,.4); color: #ff9d9d; border-radius: 5px; padding: 2px 8px;
  margin: 0 4px 4px 0; cursor: pointer; }
.cftpk-chip2 { display: inline-block; font-size: 11px; background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31));
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); border-radius: 5px;
  padding: 2px 8px; margin: 0 4px 4px 0; opacity: .85; }
.cftpk-act { display: flex; gap: 8px; padding: 6px 12px 12px; align-items: center; margin-top: auto; }
.cftpk-act input[type=range] { flex: 1; accent-color: ${ACCENT}; height: 14px; min-width: 0; }
.cftpk-act .v { color: ${ACCENT}; font-size: 11px; width: 36px; text-align: right; }
.cftpk.compact .cftpk-grid { --cftpk-cw: 119px; }
.cftpk-card { position: relative; border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 8px; overflow: hidden; cursor: pointer;
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); }
.cftpk-card:hover { border-color: ${ACCENT}; }
.cftpk-card.sel { border-color: ${ACCENT}; box-shadow: 0 0 0 1.5px ${ACCENT}; }
.cftpk-card.hl { border-color: #7db4e0; box-shadow: 0 0 0 1.5px #7db4e0; }
.cftpk-card.kb { outline: 2px solid #7db4e0; outline-offset: -2px; }
.cftpk-card img { width: 100%; aspect-ratio: 4/3; object-fit: cover; display: block; background: #17171a; }
.cftpk-card .cftpk-ph { width: 100%; aspect-ratio: 4/3; display: flex; align-items: center;
  justify-content: center; font-size: 26px; font-weight: 600; color: rgba(255,255,255,.85); }
.cftpk-card .cftpk-tick { position: absolute; top: 5px; left: 5px; width: 18px; height: 18px;
  border-radius: 50%; border: 1.5px solid rgba(255,255,255,.8); background: rgba(0,0,0,.4);
  display: flex; align-items: center; justify-content: center; font-size: 11px; color: transparent; }
.cftpk-card.sel .cftpk-tick { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
.cftpk-card .cftpk-bb { position: absolute; top: 6px; right: 6px; font-size: 9.5px; padding: 1.5px 6px;
  border-radius: 8px; color: #fff; text-shadow: 0 1px 2px rgba(0,0,0,.4); }
.cftpk-card .cftpk-fav { position: absolute; top: 27px; right: 6px; font-size: 11px; }
.cftpk-card .cftpk-upd { position: absolute; top: 44px; right: 6px; font-size: 11px; }
.cftpk-card .cftpk-ci { padding: 6px 7px 7px; }
.cftpk-card .cftpk-cn { font-size: 11.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftpk-card .cftpk-cen { font-size: 9.5px; opacity: .5; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 1px; }
.cftpk-tbtn { margin-left: 8px; font-size: 10px; padding: 1px 6px; border-radius: 4px;
  border: 1px solid rgba(255,255,255,.22); background: transparent; color: inherit; cursor: pointer; }
.cftpk-tbtn:hover { border-color: #e05252; color: #ff9d9d; }
.cftpk-zhdst { margin-top: 5px; padding-top: 5px; border-top: 1px dashed rgba(255,255,255,.15); opacity: .95; }
.cftpk-card .cftpk-ct { font-size: 10px; opacity: .6; margin-top: 2px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftpk-card .cftpk-cs { display: flex; gap: 8px; font-size: 10px; opacity: .6; margin-top: 3px; }
.cftpk-card .cftpk-stw { display: none; align-items: center; gap: 6px; margin: 0 7px 7px; }
.cftpk-card.sel .cftpk-stw { display: flex; }
.cftpk-card .cftpk-stw input { flex: 1; accent-color: ${ACCENT}; height: 14px; min-width: 0; }
.cftpk-card .cftpk-stw .v { font-size: 10.5px; color: ${ACCENT}; width: 34px; text-align: right; }
/* —— v0.6 卡片去按钮：hover 显现的 15px 迷你 ℹ ——
   位置：base 徽章左侧同一行（不进内容区、不遮图）。徽章宽度不定（SDXL ~30px / 🔞 MOSS Image ~78px），
   CSS 的 right:56px 只是 JS 未跑时的兜底；bindCards 渲染后按 .cftpk-bb 的 offsetWidth 实测设置
   inline right = 徽章宽 + 12px，保证贴着徽章左缘且永不重叠。 */
.cftpk-card .cftpk-mini-info { position: absolute; top: 6px; right: 56px; width: 15px; height: 15px;
  border-radius: 50%; background: rgba(0,0,0,.5); border: 1px solid rgba(255,255,255,.35);
  color: #fff; font-size: 9px; font-style: italic; font-weight: 700; display: flex;
  align-items: center; justify-content: center; cursor: help; opacity: 0; user-select: none; }
.cftpk-card:hover .cftpk-mini-info { opacity: .9; }
.cftpk-card .cftpk-mini-info:hover { border-color: #7db4e0; color: #7db4e0; opacity: 1; }
.cftpk-foot { display: flex; align-items: center; gap: 10px; padding: 10px 26px 10px 16px;
  border-top: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); }
.cftpk-count { font-size: 12px; }
.cftpk-count b { color: ${ACCENT}; }
.cftpk-clear { font-size: 11px; color: inherit; opacity: .55; background: none; border: none;
  cursor: pointer; text-decoration: underline; }
.cftpk-clear:hover { opacity: 1; }
.cftpk-btn { font-size: 12px; padding: 6.5px 14px; border-radius: 7px; cursor: pointer; }
.cftpk-btns { background: transparent; border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  color: inherit; opacity: .8; }
.cftpk-btns:hover { opacity: 1; border-color: ${ACCENT}; }
.cftpk-btnp { margin-left: auto; background: ${ACCENT}; border: 1px solid ${ACCENT}; color: #fff; font-weight: 500; }
.cftpk-btnp:hover { filter: brightness(1.08); }
.cftpk-inj { display: flex; align-items: center; gap: 5px; font-size: 11px; opacity: .85;
  cursor: pointer; user-select: none; white-space: nowrap; }
.cftpk-inj:hover { opacity: 1; }
.cftpk-inj input { accent-color: ${ACCENT}; margin: 0; }
.cftpk-empty { grid-column: 1/-1; text-align: center; opacity: .5; padding: 40px 0; }
.cftpk-loading { grid-column: 1/-1; text-align: center; opacity: .6; padding: 60px 0; }
/* —— v0.5 弹窗可调大小 + 详情三 tab（对齐设计稿 cft-picker-v5-detail-mockup）—— */
.cftpk-grip { position: absolute; right: 2px; bottom: 2px; width: 14px; height: 14px; opacity: .5;
  background: repeating-linear-gradient(135deg, transparent 0 3px, #888 3px 4px); cursor: nwse-resize; z-index: 10; }
.cftpk-grip:hover { opacity: .9; }
.cftpk-atabs { display: flex; flex: none; border-bottom: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); }
.cftpk-atab { flex: 1; text-align: center; font-size: 12px; padding: 9px 0; opacity: .6; cursor: pointer;
  border-bottom: 2px solid transparent; user-select: none; }
.cftpk-atab:hover { opacity: .85; }
.cftpk-atab.on { opacity: 1; color: #fff; border-bottom-color: ${ACCENT}; }
.cftpk-abody { flex: 1; overflow-y: auto; padding: 10px 14px 14px; min-height: 0; }
.cftpk-abody::-webkit-scrollbar { width: 8px; }
.cftpk-abody::-webkit-scrollbar-thumb { background: var(--cftpk-border, var(--border-color, #3d3d46)); border-radius: 4px; }
.cftpk-abody .cftpk-hero { margin: 0 0 8px; }
.cftpk-abody .cftpk-thumbs { padding: 0 0 8px; }
.cftpk-abody .cftpk-meta { padding: 2px 0 8px; }
.cftpk-abody .cftpk-sec { padding: 4px 0 8px; }
.cftpk-abody .cftpk-act { padding: 6px 0 0; margin-top: 2px; }
.cftpk-desc { font-size: 11.5px; line-height: 1.7; opacity: .85; background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31));
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); border-radius: 7px; padding: 8px 10px; margin-top: 6px; }
.cftpk-pblock { background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 7px; padding: 8px 10px; font-size: 11.5px; line-height: 1.6; font-family: Consolas, monospace;
  white-space: pre-wrap; word-break: break-word; }
.cftpk-pblock.ok { color: #8fd8a8; }
.cftpk-pact { display: flex; gap: 6px; margin-top: 6px; }
.cftpk-pbtn { font-size: 11px; padding: 4px 10px; border-radius: 6px; border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  background: transparent; color: inherit; cursor: pointer; }
.cftpk-pbtn:hover { border-color: ${ACCENT}; color: ${ACCENT}; }
.cftpk-draft { width: 100%; min-height: 64px; resize: vertical; display: block; margin-top: 6px;
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 7px; color: inherit; font-size: 11.5px; line-height: 1.6; font-family: Consolas, monospace;
  padding: 8px 10px; outline: none; }
.cftpk-draft:focus { border-color: ${ACCENT}; }
.cftpk-rcases { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
.cftpk-rcase { border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); border-radius: 7px; overflow: hidden;
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); cursor: pointer; }
.cftpk-rcase img { width: 100%; height: 92px; object-fit: cover; display: block; background: #222; }
.cftpk-rcase .p { font-size: 10px; line-height: 1.45; padding: 4px 6px; opacity: .75; max-height: 44px; overflow: hidden; }
.cftpk-rcase:hover { border-color: ${ACCENT}; }
.cftpk-rcase .ins { font-size: 10px; padding: 2px 6px; margin: 0 6px 5px; border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 5px; background: transparent; color: inherit; cursor: pointer; }
.cftpk-rcase .ins:hover { border-color: ${ACCENT}; color: ${ACCENT}; }
.cftpk-cmeta { font-size: 10px; opacity: .5; margin: 2px 0 10px; line-height: 1.6; }
.cftpk-crev { border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); border-radius: 8px;
  padding: 8px 10px; margin-bottom: 8px; background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); }
.cftpk-crev .cu { display: flex; align-items: center; gap: 8px; font-size: 12px; flex-wrap: wrap; }
.cftpk-crev .cu b { color: #fff; }
.cftpk-cs2 { font-size: 10.5px; opacity: .6; }
.cftpk-ct { font-size: 11.5px; line-height: 1.6; margin-top: 5px; opacity: .85; white-space: pre-wrap; word-break: break-word; }
.cftpk-stars { color: #f5b942; font-size: 11px; letter-spacing: 1px; }
.cftpk-rec { font-size: 10px; border-radius: 4px; padding: 1px 6px; opacity: .7;
  border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46)); }
.cftpk-rec.y { background: rgba(143,216,168,.15); color: #8fd8a8; border-color: rgba(143,216,168,.4); opacity: 1; }
.cftpk-craw { font-family: Consolas, monospace; font-size: 11px; line-height: 1.5; white-space: pre-wrap; word-break: break-word;
  background: var(--cftpk-input, var(--comfy-input-bg, #2b2b31)); border: 1px solid var(--cftpk-border, var(--border-color, #3d3d46));
  border-radius: 7px; padding: 8px 10px; margin: 0; max-height: 60vh; overflow-y: auto; }
.cftpk-cempty { font-size: 11.5px; opacity: .6; line-height: 1.7; padding: 14px 0; }
.cftpk-cwait { font-size: 11.5px; opacity: .6; line-height: 1.7; padding: 14px 0; }
.cftpk-cerr { font-size: 11.5px; color: #ff9d9d; line-height: 1.7; padding: 14px 0; }
/* —— v0.6 侧栏滑入/滑出 + 弹窗宽度过渡（拖拽把手改 inline width 时临时禁用）—— */
.cftpk { transition: width .18s ease; }
.cftpk.resizing { transition: none; }
.cftpk-aside { transition: transform .18s ease, opacity .18s ease; }
.cftpk-aside.a-enter, .cftpk-aside.a-leave { transform: translateX(24px); opacity: 0; }
/* —— v0.6 hover 大预览面板（660×500 目标档，视口 clamp；结构对齐 cft-picker-v6b）—— */
.cftpk-hpanel { position: fixed; z-index: 30; display: flex; flex-direction: column; overflow: hidden;
  background: #232329; color: #e8e8ec; border: 1px solid #4a4a58; border-radius: 12px;
  box-shadow: 0 18px 50px rgba(0,0,0,.65);
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px; }
.cftpk-hpanel * { box-sizing: border-box; }
.cftpk-hphd { display: flex; align-items: center; gap: 8px; padding: 9px 12px 7px; border-bottom: 1px solid #3d3d46; flex: none; }
.cftpk-hphd b { font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cftpk-hphd .tag { font-size: 10px; color: #fff; border-radius: 8px; padding: 1.5px 8px; flex: none; }
.cftpk-hphd .mid { margin-left: auto; font-size: 10.5px; opacity: .55; flex: none; }
.cftpk-hpbody { flex: 1; display: flex; min-height: 0; }
.cftpk-hpleft { width: 340px; flex: none; padding: 10px 0 0 12px; display: flex; flex-direction: column; min-height: 0; }
.cftpk-hpmain { aspect-ratio: 4/3; border-radius: 9px; overflow: hidden; background: #17171a; position: relative;
  display: flex; align-items: center; justify-content: center; font-size: 34px; font-weight: 600; color: rgba(255,255,255,.8); }
.cftpk-hpmain img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cftpk-hpmain .idx { position: absolute; bottom: 6px; right: 8px; font-size: 10px;
  background: rgba(0,0,0,.6); padding: 1px 8px; border-radius: 8px; }
.cftpk-hpthumbs { display: flex; gap: 6px; padding: 8px 0 0; overflow-x: auto; min-height: 44px; }
.cftpk-hpthumbs img { width: 58px; height: 44px; object-fit: cover; border-radius: 4px;
  border: 1.5px solid transparent; flex: none; cursor: pointer; background: #17171a; }
.cftpk-hpthumbs img.cur { border-color: ${ACCENT}; }
.cftpk-hpright { flex: 1; min-width: 0; padding: 10px 12px 0; display: flex; flex-direction: column; min-height: 0; }
.cftpk-hpgrid { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; font-size: 11px; flex: none; }
.cftpk-hpgrid .k { opacity: .5; }
.cftpk-hpgrid .v { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.cftpk-hpsk { font-size: 10px; opacity: .5; margin: 8px 0 4px; flex: none; }
.cftpk-hpword { display: inline-block; font-size: 10.5px; background: rgba(224,82,82,.16);
  border: 1px solid rgba(224,82,82,.4); color: #ff9d9d; border-radius: 5px; padding: 1.5px 7px;
  margin: 0 4px 4px 0; cursor: pointer; }
.cftpk-hpdesc { flex: 1; min-height: 0; overflow-y: auto; background: #2b2b31; border: 1px solid #3d3d46;
  border-radius: 8px; padding: 9px 11px; font-size: 11px; line-height: 1.75;
  white-space: pre-wrap; word-break: break-word; }
.cftpk-hpdesc::-webkit-scrollbar { width: 8px; }
.cftpk-hpdesc::-webkit-scrollbar-thumb { background: #3d3d46; border-radius: 4px; }
.cftpk-hpacts { display: flex; gap: 7px; padding: 9px 12px 11px; border-top: 1px solid #3d3d46; flex: none; }
.cftpk-hpbtn { flex: 1; font-size: 11.5px; padding: 7px 0; border-radius: 7px; border: 1px solid #3d3d46;
  background: transparent; color: inherit; cursor: pointer; text-align: center; }
.cftpk-hpbtn:hover { border-color: ${ACCENT}; color: ${ACCENT}; }
.cftpk-hpbtn.p { background: ${ACCENT}; border-color: ${ACCENT}; color: #fff; }
.cftpk-hpbtn.p:hover { filter: brightness(1.1); color: #fff; }
/* —— v0.6 右键菜单（卡片快捷操作，零占地）—— */
.cftpk-ctxmenu { position: fixed; z-index: 40; width: 210px; background: #232329; color: #e8e8ec;
  border: 1px solid #4a4a58; border-radius: 9px; box-shadow: 0 14px 40px rgba(0,0,0,.6);
  overflow: hidden; padding: 4px; font-size: 12px;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; }
.cftpk-ctxmenu .mi { padding: 6px 10px; border-radius: 6px; cursor: pointer;
  display: flex; gap: 8px; align-items: center; }
.cftpk-ctxmenu .mi:hover { background: rgba(224,82,82,.15); color: #ff9d9d; }
`;

const BASE_COLORS = {
  "MOSS Image": "#8b5cf6", "MiniMax H3": "#3b82f6", "Qwen": "#22c55e",
  "SDXL": "#f59e0b", "Krea": "#ec4899", "Flux": "#14b8a6",
};
function baseColor(b) {
  if (!b) return "#7b7f8a";
  for (const k of Object.keys(BASE_COLORS)) if (b.startsWith(k)) return BASE_COLORS[k];
  return "#7b7f8a";
}
function placeholderColor(name) {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) % 360;
  return `hsl(${h},30%,40%)`;
}
function fmtDl(n) { return n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n); }

// 🔞 NSFW 显示偏好：默认关（库内 NSFW 条目一律隐藏）；开过一次的选择记住
function nsfwPref() {
  try { return localStorage.getItem("cftpk_nsfw") === "1"; } catch { return false; }
}
function saveNsfwPref(on) {
  try { localStorage.setItem("cftpk_nsfw", on ? "1" : "0"); } catch { /* 隐私模式等场景忽略 */ }
}
// 🎯 触发词插入开关：默认开（应用到节点/展开为链时把触发词追加进正向 CLIPTextEncode）
function injWordsPref() {
  try { return localStorage.getItem("cftpk_inj_words") !== "0"; } catch { return true; }
}
function saveInjWordsPref(on) {
  try { localStorage.setItem("cftpk_inj_words", on ? "1" : "0"); } catch { /* 忽略 */ }
}

function fmtDate(ms) {
  const d = new Date(ms * 1000);
  return isNaN(d) ? "—" : d.toISOString().slice(0, 10);
}

// 宿主 toast：ComfyUI extensionManager 不可用时静默（通知失败不中断弹窗操作）
function toast(summary, detail = "", severity = "info") {
  try { app.extensionManager.toast.add({ severity, summary, detail, life: 5000 }); } catch { /* 静默 */ }
}

// 点一下复制并短暂回显「已复制 ✓」
function copyFlash(el, text) {
  navigator.clipboard?.writeText(text).then(() => {
    const old = el.textContent;
    el.textContent = "已复制 ✓";
    setTimeout(() => { el.textContent = old; }, 1200);
  }).catch(() => {});
}

// 解析 `<主干>_评论.txt` 归档（桌面端 tRPC 下载的半结构化文本）。
// 形状实测：`#`/`=====` 开头为 meta/段头（含「抓取时间: …」；Comments 段内有 [结论] 行说明该段数据质量）；
// 评价条目以「【用户名】 评分:N 推荐:是/否 YYYY…」起始，其后行归入该条，直到下一个【行或段头；
// 评论文本 = 该条其余行拼接（去首尾空行，保留内部换行）。
// 解析不出任何评价时调用方应回退展示原文，不丢信息。
export function parseComments(txt) {
  const lines = String(txt ?? "").split(/\r?\n/);
  const out = { fetchTime: "", conclusions: [], reviews: [] };
  const TIME_RE = /抓取时间[:：]\s*(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?)/;
  let cur = null;
  let inCommentsSeg = false;
  const flush = () => {
    if (!cur) return;
    cur.text = cur._body.join("\n").replace(/^\s+|\s+$/g, "");
    delete cur._body;
    out.reviews.push(cur);
    cur = null;
  };
  for (const line of lines) {
    if (/^=====/.test(line)) {
      inCommentsSeg = /^=====\s*评论/.test(line);
      flush();
      if (!out.fetchTime) {
        const m = line.match(TIME_RE);
        if (m) out.fetchTime = m[1];
      }
      continue;
    }
    if (/^#/.test(line)) {
      if (!out.fetchTime) {
        const m = line.match(TIME_RE);
        if (m) out.fetchTime = m[1];
      }
      continue;
    }
    const um = line.match(/^【([^】]+)】\s*(.*)$/);
    if (um) {
      flush();
      const tail = um[2] || "";
      const sm = tail.match(/评分[:：]\s*(\d+)/);
      const rm = tail.match(/推荐[:：]\s*(是|否)/);
      // 年份取】之后的行内 4 位数字——用户名可能自带数字（如 popim48846589），不能全行扫
      const ym = tail.match(/\d{4}/);
      cur = { user: um[1].trim(), score: sm ? +sm[1] : null, rec: rm ? rm[1] === "是" : null,
        year: ym ? ym[0] : "", text: "", _body: [] };
      continue;
    }
    if (cur) {
      if (/^\[/.test(line)) continue;   // [通道]/[结果] 等段内注记不混进评论文本
      cur._body.push(line);
    } else if (inCommentsSeg && /^\[结论\]/.test(line)) {
      out.conclusions.push(line.trim());
    }
  }
  flush();
  return out;
}

// 提示词草稿 = 触发词 + 用户输入主体；两头可为空，逗号只在两段都有时出现
export function buildDraft(words, body) {
  const w = (Array.isArray(words) ? words : []).map(s => String(s).trim()).filter(Boolean).join(", ");
  const b = String(body ?? "").trim();
  return w && b ? w + ", " + b : (w || b);
}

// 由底模文件名猜 baseModel 名：norm(base) 是 norm(文件名) 的子串即命中，取最长者。
// 例：moss_image_sft_bf16.safetensors → 含 "mossimage" → base "MOSS Image"。
function guessBase(modelFile, items) {
  if (!modelFile || !Array.isArray(items)) return "";
  const norm = s => String(s).toLowerCase().replace(/[^a-z0-9]/g, "");
  const base = String(modelFile).split(/[\\/]/).pop();
  const m = norm(base);
  if (!m) return "";
  let best = "";
  for (const it of items) {
    const b = it?.base;
    if (!b) continue;
    const nb = norm(b);
    if (nb.length >= 4 && m.includes(nb) && nb.length > norm(best).length) best = b;
  }
  return best;
}

async function loadData(force) {
  if (!force && DATA && Date.now() - DATA_AT < DATA_TTL) return DATA;
  const resp = await fetch("/cft/loras");
  DATA = await resp.json();
  DATA_AT = Date.now();
  return DATA;
}

// /cft/detail 模块级缓存（跨弹窗存活）：hover 大面板与评论 tab 共用，promise 去重，
// 同一模型第二次打开秒出（设计稿 v6b 性能规则）
const DETAIL_FETCHER = async (name) => {
  const r = await fetch("/cft/detail?p=" + nameB64(name));
  const d = await r.json();
  if (!d?.ok) throw new Error(d?.msg || "接口返回异常");
  return d;
};
const DETAIL_CACHE = createDetailCache(DETAIL_FETCHER);

// 中文显示名优先（桌面端翻译/改名写入），英文原名/本地文件名始终作为第二行保留：
// 工作流里引用的是英文名，卡片上不能只剩中文，否则又回到「对不上号」。
function displayLabel(it) {
  return it.display_zh || (it.display && it.display !== it.file ? it.display : it.file);
}
function originalLabel(it) {
  const label = displayLabel(it);
  const original = it.display || it.file || it.name;
  return original && original !== label ? original : "";
}

// 显示用翻译：经插件同源路由转桌面端翻译服务；不写任何文件，不碰提示词/触发词。
const ZH_CACHE = new Map();
async function translateText(text) {
  const source = String(text || "");
  if (!source.trim()) return "";
  if (ZH_CACHE.has(source)) return ZH_CACHE.get(source);
  try {
    const chunks = [];
    for (let i = 0; i < source.length; i += 4000) chunks.push(source.slice(i, i + 4000));
    if (chunks.length > 20) return "";
    const r = await fetch("/cft/translate", {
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

function cardHtml(it, selMap, detailName) {
  const sel = selMap.has(it.name);
  const v = selMap.get(it.name)?.sm ?? 1;
  const label = displayLabel(it);
  const original = originalLabel(it);
  const sub = it.words?.length ? "🎯 " + it.words.join(", ")
    : (it.tags?.length ? it.tags.slice(0, 4).join(" · ") : (it.creator || "—"));
  const img = it.preview
    ? `<img loading="lazy" src="${esc(it.preview)}" alt="" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'">
       <div class="cftpk-ph" style="display:none;background:${placeholderColor(it.name)}">${esc(it.display.charAt(0).toUpperCase() || "L")}</div>`
    : `<div class="cftpk-ph" style="background:${placeholderColor(it.name)}">${esc(it.display.charAt(0).toUpperCase() || "L")}</div>`;
  // v0.6：卡片零按钮——操作收进迷你 ℹ 的 hover 面板 / 右键菜单 / 双击
  return `<div class="cftpk-card${sel ? " sel" : ""}${detailName === it.name ? " hl" : ""}" data-nm="${esc(it.name)}">
    <span class="cftpk-tick">✓</span>
    ${it.fav ? '<span class="cftpk-fav">⭐</span>' : ""}${it.upd ? '<span class="cftpk-upd" title="桌面端检测到新版本">⟳</span>' : ""}
    <span class="cftpk-bb" style="background:${baseColor(it.base)}">${it.nsfw ? "🔞 " : ""}${esc(it.base || "未标记")}</span>
    <span class="cftpk-mini-info" data-mini title="悬停预览 · 点击开详情 · 双击卡片开详情">i</span>
    ${img}
    <div class="cftpk-ci">
      <div class="cftpk-cn" title="${esc(label)}">${esc(label)}</div>
      ${original ? `<div class="cftpk-cen" title="${esc(original)}">${esc(original)}</div>` : ""}
      <div class="cftpk-ct" title="${esc(sub)}">${esc(sub)}</div>
      <div class="cftpk-cs"><span>⬇ ${fmtDl(it.dl || 0)}</span><span>${it.size_mb} MB</span><span>${esc(it.nest)}</span></div>
    </div>
    <div class="cftpk-stw"><input type="range" min="0" max="2" step="0.05" value="${v}" data-st="${esc(it.name)}"><span class="v">×${v}</span></div>
  </div>`;
}

export async function openPicker({ current = [], onApply, onExpand, baseHint = "" }) {
  if (!document.getElementById("cftpk-style")) {
    const st = document.createElement("style");
    st.id = "cftpk-style";
    st.textContent = CSS;
    document.head.appendChild(st);
  }
  const selMap = new Map();
  for (const e of current) {
    if (e && e.name && e.on !== false) selMap.set(e.name, { sm: e.sm ?? 1, sc: e.sc ?? e.sm ?? 1 });
  }
  const state = { q: "", base: "", fav: false, sort: "name", compact: false, nsfw: nsfwPref(), hi: 0,
    detail: null, detailK: 0,
    detailTab: "info",          // 详情侧栏当前 tab（info/prompt/comments）
    detailDraft: new Map() };   // name → 提示词草稿的用户输入主体（textarea 按条目记忆）
  // 底模预筛：数据就绪后按 baseHint 猜一次（用户没手选过才生效）
  let presetBase = "";

  const back = document.createElement("div");
  back.className = "cftpk-back";
  overlay = back;
  document.body.appendChild(back);

  // —— v0.6 hover 大预览面板状态（本次弹窗生命周期内）——
  const hp = { el: null, name: null, openTimer: 0, closeTimer: 0 };
  let ctxEl = null;          // 右键菜单元素
  let clickTimer = 0;        // 单击延时选中定时器（dblclick 时取消）
  let clickName = "";
  let lastVisible = [];      // 当前渲染出来的可见条目（键盘导航用）
  let asideLeaveTimer = 0;   // 侧栏滑出动画结束后再真正收回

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
    // 多行草稿 textarea 里按 ESC 是「结束编辑」，不该把整个弹窗关掉
    if (ev.target?.tagName === "TEXTAREA") return;
    // 分层关闭：右键菜单 → hover 面板 → 整个弹窗
    if (ctxEl) { hideCtxMenu(); return; }
    if (hp.el) { hidePanel(); return; }
    close();
  };
  document.addEventListener("keydown", escHandler);
  back.addEventListener("mousedown", (ev) => { if (ev.target === back) close(); });

  back.innerHTML = `<div class="cftpk">
    <div class="cftpk-head"><span class="cftpk-title">从 LoRA 库选择</span>
      <span class="cftpk-sub" data-sub>加载中…</span>
      <button class="cftpk-btn" data-testrun title="批量试跑：每个 LoRA 两张（真实版 + 卡通版）">⚡ 批量试跑</button>
      <span class="cftpk-x">✕</span></div>
    <div class="cftpk-search">🔍<input data-q placeholder="搜索名称 / 触发词 / 标签 / 作者 / 目录…"></div>
    <div class="cftpk-filters" data-filters></div>
    <div class="cftpk-body">
      <div class="cftpk-grid" data-grid><div class="cftpk-loading">正在扫描 LoRA 库…</div></div>
      <div class="cftpk-aside" data-aside></div>
    </div>
    <div class="cftpk-foot"><span class="cftpk-count">已选 <b>0</b> 个</span>
      <button class="cftpk-clear">清空</button>
      <span class="cftpk-presets"><select data-preset aria-label="LoRA 预设"><option value="">预设…</option></select>
        <button class="cftpk-btn" data-preset-save title="把当前选择存成预设（跨工作流复用）">存预设</button>
        <button class="cftpk-btn" data-preset-del title="删除选中的预设">删</button></span>
      <label class="cftpk-inj" title="应用/展开时把已选 LoRA 的触发词追加到正向 CLIPTextEncode"><input type="checkbox" data-inj>🎯 触发词</label>
      <button class="cftpk-btn cftpk-btns" data-exp>展开为标准 LoraLoader 链</button>
      <button class="cftpk-btn cftpk-btnp" data-apply>应用到节点</button></div>
    <div class="cftpk-grip" data-grip title="拖拽调整大小 · 双击回默认档"></div>
  </div>`;

  const root = back.querySelector(".cftpk");
  const grid = root.querySelector("[data-grid]");
  const aside = root.querySelector("[data-aside]");
  const filters = root.querySelector("[data-filters]");
  const sub = root.querySelector("[data-sub]");
  const countEl = root.querySelector(".cftpk-count");
  const presetSel = root.querySelector("[data-preset]");

  // —— LoRA 堆栈预设：插件状态目录里的 presets.json，跨工作流复用 ——
  // 预设只存名字 + 强度；库里找不到的名字不静默丢弃，应用时显式报数。
  let presets = [];
  function fillPresets(selected) {
    if (!presetSel) return;
    presetSel.innerHTML = '<option value="">预设…</option>' + presets.map(p =>
      `<option value="${esc(p.id)}"${p.id === selected ? " selected" : ""}>${esc(p.name)} (${p.count})</option>`).join("");
  }
  async function loadPresets() {
    try {
      const res = await fetch("/cft/presets");
      const data = await res.json();
      presets = Array.isArray(data.items) ? data.items : [];
    } catch { presets = []; }
    fillPresets(presetSel?.value || "");
  }
  function applyPreset(id) {
    const preset = presets.find(p => p.id === id);
    if (!preset) return;
    const known = new Set((DATA?.items || []).map(it => it.name));
    const missing = [];
    selMap.clear();
    for (const item of preset.items || []) {
      if (known.has(item.name)) selMap.set(item.name, { sm: item.sm ?? 1, sc: item.sc ?? item.sm ?? 1 });
      else missing.push(item.name);
    }
    refresh();
    if (missing.length) toast("预设已套用，但 " + missing.length + " 个 LoRA 本地找不到",
      missing.slice(0, 3).join("；"), "warn");
    else toast("已套用预设：" + preset.name, `${selMap.size} 个 LoRA`, "success");
  }
  presetSel?.addEventListener("change", () => { if (presetSel.value) applyPreset(presetSel.value); });
  root.querySelector("[data-preset-save]")?.addEventListener("click", async () => {
    if (!selMap.size) { toast("没有可保存的选择", "先勾选几个 LoRA 再存预设", "warn"); return; }
    const name = window.prompt("预设名称", "我的组合");
    if (!name || !name.trim()) return;
    const items = [...selMap.entries()].map(([nm, v]) => ({ name: nm, sm: v.sm, sc: v.sc, on: true }));
    try {
      const res = await fetch("/cft/presets", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name.trim(), items }) });
      const data = await res.json();
      if (!data.ok) throw new Error(data.msg || "保存失败");
      presets = data.items || presets;
      fillPresets(data.preset?.id || "");
      toast("预设已保存", data.preset?.name || name.trim(), "success");
    } catch (e) { toast("预设保存失败", String(e).slice(0, 120), "warn"); }
  });
  root.querySelector("[data-preset-del]")?.addEventListener("click", async () => {
    const id = presetSel?.value;
    if (!id) { toast("先选一个预设", "下拉里选要删除的预设", "warn"); return; }
    const preset = presets.find(p => p.id === id);
    if (!window.confirm(`删除预设「${preset?.name || id}」？`)) return;
    try {
      const res = await fetch("/cft/presets/delete", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id }) });
      const data = await res.json();
      if (!data.ok) throw new Error(data.msg || "删除失败");
      presets = data.items || [];
      fillPresets("");
      toast("预设已删除", preset?.name || "", "success");
    } catch (e) { toast("预设删除失败", String(e).slice(0, 120), "warn"); }
  });
  loadPresets();

  root.querySelector(".cftpk-x").addEventListener("click", close);
  root.querySelector("[data-testrun]")?.addEventListener("click", () => {
    const names = selMap.size ? [...selMap.keys()] : visible(DATA?.items || []).map(it => it.name);
    if (!names.length) { toast("没有可测试的 LoRA", "先勾选或筛选出 LoRA"); return; }
    openTestRun({
      loras: names,
      items: DATA?.items || [],
      onInsert: (name) => {
        if (!selMap.has(name)) { selMap.set(name, { sm: 0.8, sc: 0.8 }); refresh(); }
      },
    }).catch(e => console.error("[cft-lora-picker]", e));
  });
  // 键盘导航：方向键移动高亮（网格按列跳）、Enter/Space 选中、/ 聚焦搜索；输入框里不抢键
  kbHandler = (ev) => {
    const tag = String(ev.target?.tagName || "").toUpperCase();
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
    if (ev.key === "/" && !typing) {
      ev.preventDefault();
      root.querySelector("[data-q]")?.focus();
      return;
    }
    if (typing || tag === "BUTTON" || tag === "A") return;
    if (ev.key === "Enter" || ev.key === " " || ev.key === "Spacebar") {
      const it = lastVisible[state.hi];
      if (it) { ev.preventDefault(); toggleSelect(it.name); }
      return;
    }
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"].includes(ev.key)) return;
    if (!lastVisible.length) return;
    ev.preventDefault();
    state.hi = stepGridIndex(state.hi, gridCols(), lastVisible.length, ev.key);
    paintHighlight();
  };
  document.addEventListener("keydown", kbHandler);

  // —— 弹窗可调大小（右下角把手）：拖拽实时改宽高、mouseup 记忆到 localStorage，双击回默认档 ——
  // v0.6：弹窗宽度加了 transition，拖拽期间临时禁用，避免 inline width 跟不上动画
  try {
    const sz = JSON.parse(localStorage.getItem("cftpk_size") || "null");
    if (sz && sz.w >= 620 && sz.h >= 480) {
      root.style.width = Math.max(620, Math.min(sz.w, Math.round(window.innerWidth * 0.96))) + "px";
      root.style.height = Math.max(480, Math.min(sz.h, Math.round(window.innerHeight * 0.92))) + "px";
    }
  } catch { /* localStorage 不可用则忽略 */ }
  const grip = root.querySelector("[data-grip]");
  grip.addEventListener("mousedown", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    root.classList.add("resizing");
    const r = root.getBoundingClientRect();
    const st = { x: ev.clientX, y: ev.clientY, w: r.width, h: r.height };
    const move = (e2) => {
      const W = Math.max(620, Math.min(window.innerWidth * 0.96, st.w + (e2.clientX - st.x)));
      const H = Math.max(480, Math.min(window.innerHeight * 0.92, st.h + (e2.clientY - st.y)));
      root.style.width = Math.round(W) + "px";
      root.style.height = Math.round(H) + "px";
    };
    const up = () => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      root.classList.remove("resizing");
      try {
        const r2 = root.getBoundingClientRect();
        localStorage.setItem("cftpk_size", JSON.stringify({ w: Math.round(r2.width), h: Math.round(r2.height) }));
      } catch { /* 忽略 */ }
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  });
  grip.addEventListener("dblclick", () => {
    root.style.width = "";
    root.style.height = "";
    try { localStorage.removeItem("cftpk_size"); } catch { /* 忽略 */ }
  });

  // —— v0.6 详情侧栏滑入/滑出（180ms，展开与收回都过渡）——
  function playAsideEnter() {
    aside.classList.add("a-enter");
    requestAnimationFrame(() => requestAnimationFrame(() => aside.classList.remove("a-enter")));
  }
  function openDetail(name) {
    clearTimeout(asideLeaveTimer);
    aside.classList.remove("a-leave");
    state.detail = name;
    state.detailK = 0;
    refresh();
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
      refresh();
    }, 180);
  }

  // —— v0.6 hover 大预览面板 ——
  function hidePanel() {
    clearTimeout(hp.openTimer);
    clearTimeout(hp.closeTimer);
    hp.openTimer = 0;
    hp.closeTimer = 0;
    if (hp.el) { hp.el.remove(); hp.el = null; }
    hp.name = null;
  }
  function schedulePanelClose(delay = 150) {
    clearTimeout(hp.closeTimer);
    hp.closeTimer = setTimeout(() => hidePanel(), delay);
  }
  function showLoraPanel(it, anchorEl) {
    hidePanel();
    if (!anchorEl?.isConnected) return;   // 锚点已被 refresh 重建则放弃
    const vw = window.innerWidth, vh = window.innerHeight;
    const { w, h } = clampPanelSize(vw, vh);
    const nImgs = Math.max(1, it.n_imgs || 0);
    const thumb = i => (it.preview || `/cft/preview?p=${nameB64(it.name)}`).replace(/k=\d+$/, "k=" + i);
    const label = displayLabel(it);
    const original = originalLabel(it);
    const words = Array.isArray(it.words) ? it.words : [];
    const rows = [
      original ? ["原名", esc(original)] : null,
      it.creator ? ["作者", esc(it.creator)] : null,
      ["下载量", (it.dl || 0).toLocaleString()],
      ["大小", `${it.size_mb} MB`],
      ["所在目录", esc(it.nest || "(根目录)")],
    ].filter(Boolean).map(([k, v]) => `<span class="k">${k}</span><span class="v" title="${v}">${v}</span>`).join("");
    const el = document.createElement("div");
    el.className = "cftpk-hpanel";
    el.style.width = w + "px";
    el.style.height = h + "px";
    el.innerHTML = `
      <div class="cftpk-hphd"><b title="${esc(it.name)}">${esc(label)}</b>
        <span class="tag" style="background:${baseColor(it.base)}">${it.nsfw ? "🔞 " : ""}${esc(it.base || "未标记")}</span>
        ${it.model_id ? `<span class="mid">模型ID ${esc(it.model_id)}</span>` : ""}</div>
      <div class="cftpk-hpbody">
        <div class="cftpk-hpleft">
          <div class="cftpk-hpmain" data-main style="background:${placeholderColor(it.name)}">${it.preview
            ? `<img loading="lazy" src="${esc(thumb(0))}" alt="" onerror="this.style.display='none'">`
            : esc(label.charAt(0).toUpperCase() || "L")}
            ${nImgs > 1 ? `<span class="idx" data-idx>1 / ${nImgs}</span>` : ""}</div>
          ${nImgs > 1 ? `<div class="cftpk-hpthumbs" data-thumbs>${Array.from({ length: nImgs }, (_, i) =>
            `<img loading="lazy" class="${i === 0 ? "cur" : ""}" data-k="${i}" src="${esc(thumb(i))}"
              onerror="this.style.visibility='hidden'">`).join("")}</div>` : ""}
        </div>
        <div class="cftpk-hpright">
          <div class="cftpk-hpgrid">${rows}</div>
          ${words.length ? `<div class="cftpk-hpsk">触发词（点复制）</div>
            <div style="flex:none">${words.map(x => `<span class="cftpk-hpword" data-w="${esc(x)}" title="点复制">${esc(x)}</span>`).join("")}</div>` : ""}
          <div class="cftpk-hpsk" data-desck>模型说明</div>
          <div class="cftpk-hpdesc" data-desc>${esc(it.description || "") || "加载中…"}</div>
        </div>
      </div>
      <div class="cftpk-hpacts">
        <button class="cftpk-hpbtn p" data-pd>打开详情侧栏</button>
        <button class="cftpk-hpbtn" data-rv>📂 文件夹</button>
        ${words.length ? `<button class="cftpk-hpbtn" data-cw>📋 复制触发词</button>` : ""}
      </div>`;
    const pos = computePanelPosition(anchorEl.getBoundingClientRect(), w, h, vw, vh);
    el.style.left = pos.left + "px";
    el.style.top = pos.top + "px";
    // 面板内滚轮只滚说明区，不透传给背后网格 / ComfyUI 画布
    el.addEventListener("wheel", (ev) => ev.stopPropagation());
    el.addEventListener("mouseenter", () => clearTimeout(hp.closeTimer));
    el.addEventListener("mouseleave", () => schedulePanelClose());
    back.appendChild(el);
    hp.el = el;
    hp.name = it.name;

    // 缩略图切换主图
    const main = el.querySelector("[data-main]");
    const idxEl = el.querySelector("[data-idx]");
    el.querySelectorAll("[data-thumbs] img").forEach(t => t.addEventListener("click", () => {
      const img = main.querySelector("img");
      if (img) img.src = thumb(+t.dataset.k);
      if (idxEl) idxEl.textContent = (+t.dataset.k + 1) + " / " + nImgs;
      el.querySelectorAll("[data-thumbs] img").forEach(x => x.classList.toggle("cur", x === t));
    }));
    // 触发词点复制
    el.querySelectorAll("[data-w]").forEach(wEl =>
      wEl.addEventListener("click", () => copyFlash(wEl, wEl.dataset.w)));
    // 模型说明：先显示 /cft/loras 自带的（截 2000 字），再按需拉 /cft/detail 回填（缓存去重）
    const descEl = el.querySelector("[data-desc]");
    const descK = el.querySelector("[data-desck]");
    const fillDesc = () => {
      if (hp.el !== el || hp.name !== it.name) return;
      if (dc.status === "err") { descEl.textContent = "模型说明加载失败：" + dc.err; return; }
      const d = String(dc.data?.description || "");
      descEl.textContent = d.trim() || "无模型说明";
      if (descK && d) descK.textContent = `模型说明（${d.length.toLocaleString()} 字 · 滚动查看）`;
    };
    const dc = DETAIL_CACHE.get(it.name);
    if (dc.status === "loading") {
      if (!it.description) descEl.textContent = "加载中…";
      dc.promise.then(fillDesc);
    } else {
      fillDesc();
    }
    // 底部按钮
    el.querySelector("[data-pd]").addEventListener("click", () => { hidePanel(); openDetail(it.name); });
    el.querySelector("[data-rv]").addEventListener("click", () => revealLora(it));
    const cw = el.querySelector("[data-cw]");
    if (cw) cw.addEventListener("click", () => copyFlash(cw, words.join(", ")));
  }

  // —— v0.6 右键菜单（近鼠标、边缘内收、点外部关闭）——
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
    const items = [
      { icon: "ℹ", label: "打开详情侧栏", fn: () => openDetail(it.name) },
      { icon: "📂", label: "打开所在文件夹", fn: () => revealLora(it) },
      ...(it.words?.length ? [{ icon: "🎯", label: "复制触发词",
        fn: () => copyToClipboard(it.words.join(", "), "已复制触发词", it.words.join(", ")) }] : []),
      { icon: "📝", label: "复制文件名", fn: () => copyToClipboard(it.file || it.name, "已复制文件名", it.file || it.name) },
    ];
    const el = document.createElement("div");
    el.className = "cftpk-ctxmenu";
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

  // —— v0.6 反馈：📂 成败都有 toast；顺带修旧版漏 b64 的隐性 bug（后端 _b64d 解 p 参数）——
  async function revealLora(it) {
    try {
      const r = await fetch("/cft/reveal", { method: "POST", body: JSON.stringify({ p: nameB64(it.name) }) });
      if ((await r.json()).ok) { toast("已在资源管理器打开", it.nest || it.name, "success"); return true; }
      toast("打开失败", "桌面端未运行（47531 不可达）", "warn");
    } catch { toast("打开失败", "桌面端未运行（47531 不可达）", "warn"); }
    return false;
  }
  function copyToClipboard(text, summary, detail) {
    navigator.clipboard?.writeText(text)
      .then(() => toast(summary, String(detail || "").slice(0, 120), "success"))
      .catch(() => toast("复制失败", "浏览器剪贴板不可用", "warn"));
  }

  function visible(items) {
    const q = state.q.trim().toLowerCase();
    let arr = items.filter(it => {
      if (!state.nsfw && it.nsfw) return false;
      if (state.base && (it.base || "") !== state.base) return false;
      if (state.fav && !it.fav) return false;
      if (!q) return true;
      return (it.name + " " + it.display + " " + (it.name_zh || "") + " " + (it.display_zh || "")
        + " " + (it.aliases || []).join(" ") + " " + it.nest + " " + (it.tags || []).join(" ")
        + " " + (it.words || []).join(" ") + " " + (it.creator || "")).toLowerCase().includes(q);
    });
    if (state.sort === "dl") arr = arr.slice().sort((a, b) => (b.dl || 0) - (a.dl || 0));
    else if (state.sort === "size") arr = arr.slice().sort((a, b) => b.size_mb - a.size_mb);
    else if (state.sort === "new") arr = arr.slice().sort((a, b) => b.mtime - a.mtime);
    else if (state.sort === "recent") arr = sortByRecent(arr, RECENT);
    return arr;
  }

  function renderFilters(items) {
    // base chips 的计数口径 = 当前 🔞 开关下真正可见的集合（NSFW 关着就不数它们）
    const pool = state.nsfw ? items : items.filter(it => !it.nsfw);
    const counts = {};
    for (const it of pool) counts[it.base || "未标记"] = (counts[it.base || "未标记"] || 0) + 1;
    const bases = Object.keys(counts).sort((a, b) => counts[b] - counts[a]).slice(0, 8);
    let html = bases.map(b =>
      `<button class="cftpk-fchip${state.base === b ? " on" : ""}" data-base="${esc(b)}">${esc(b)} <span class="n">${counts[b]}</span></button>`).join("");
    // 🔞 chip：数字恒为库内 NSFW 总数；开=把它们显示出来，关=隐藏（默认）
    const nNsfw = items.reduce((n, it) => n + (it.nsfw ? 1 : 0), 0);
    if (nNsfw) {
      html += `<button class="cftpk-fchip${state.nsfw ? " on" : ""}" data-nsfw>🔞 NSFW <span class="n">${nNsfw}</span></button>`;
    }
    if (DATA.desktop) {
      html += `<button class="cftpk-fchip${state.fav ? " on" : ""}" data-fav>⭐ 收藏</button>`;
    }
    html += `<button class="cftpk-fchip${state.compact ? " on" : ""}" data-dens>紧凑</button>
      <select class="cftpk-sort" data-sort>
        <option value="name"${state.sort === "name" ? " selected" : ""}>按名称</option>
        <option value="dl"${state.sort === "dl" ? " selected" : ""}>按下载量</option>
        <option value="size"${state.sort === "size" ? " selected" : ""}>按大小</option>
        <option value="new"${state.sort === "new" ? " selected" : ""}>按最近添加</option>
        <option value="recent"${state.sort === "recent" ? " selected" : ""}>按最近使用</option>
      </select>`;
    filters.innerHTML = html;
    filters.querySelectorAll("[data-base]").forEach(b =>
      b.addEventListener("click", () => { state.base = state.base === b.dataset.base ? "" : b.dataset.base; refresh(); }));
    const nf = filters.querySelector("[data-nsfw]");
    if (nf) nf.addEventListener("click", () => { state.nsfw = !state.nsfw; saveNsfwPref(state.nsfw); refresh(); });
    const fv = filters.querySelector("[data-fav]");
    if (fv) fv.addEventListener("click", () => { state.fav = !state.fav; refresh(); });
    filters.querySelector("[data-dens]").addEventListener("click", () => { state.compact = !state.compact; root.classList.toggle("compact", state.compact); });
    filters.querySelector("[data-sort]").addEventListener("change", function () { state.sort = this.value; refresh(); });
  }

  function refresh() {
    if (!DATA?.items) return;
    hideCtxMenu();
    hidePanel();
    renderFilters(DATA.items);
    const arr = visible(DATA.items);
    grid.innerHTML = arr.length ? arr.map(it => cardHtml(it, selMap, state.detail)).join("")
      : '<div class="cftpk-empty">没有匹配的 LoRA</div>';
    countEl.innerHTML = `已选 <b>${selMap.size}</b> 个`;
    // 副标题反映当前可见量：NSFW 关着时明示藏了多少个，别让过滤变成静默消失
    const hidden = state.nsfw ? 0 : DATA.items.reduce((n, it) => n + (it.nsfw ? 1 : 0), 0);
    const preset = presetBase && state.base === presetBase ? ` · 已按底模 ${presetBase} 预筛` : "";
    sub.innerHTML = `${DATA.items.length - hidden} 个 LoRA` +
      (hidden ? ` · ${hidden} 个 NSFW 已隐藏` : "") + preset +
      (DATA.desktop ? " · 已连接桌面端 ⭐" : "");
    root.classList.toggle("with-detail", !!state.detail);
    renderDetail();
    bindCards(arr);
    lastVisible = arr;
    state.hi = arr.length ? Math.max(0, Math.min(arr.length - 1, Number(state.hi) || 0)) : -1;
    paintHighlight();
  }

  function gridCols() {
    const tpl = getComputedStyle(grid).gridTemplateColumns || "";
    return Math.max(1, tpl.split(" ").filter(Boolean).length);
  }

  function paintHighlight() {
    const cards = Array.from(grid.querySelectorAll(".cftpk-card"));
    cards.forEach((c, i) => c.classList.toggle("kb", i === state.hi));
    const cur = cards[state.hi];
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: "nearest" });
  }

  function bindCards(arr) {
    const byName = new Map((arr || []).map(it => [it.name, it]));
    grid.querySelectorAll(".cftpk-card").forEach(card => {
      const it = byName.get(card.dataset.nm);
      if (!it) return;
      const nm = it.name;
      // 迷你 ℹ 贴 base 徽章左缘：徽章宽度不定，按实测 offsetWidth 设 inline right（CSS 兜底 56px）
      const mini = card.querySelector(".cftpk-mini-info");
      const bb = card.querySelector(".cftpk-bb");
      if (mini && bb) mini.style.right = (bb.offsetWidth + 12) + "px";
      // 单击延时 250ms 选中（给 dblclick 让路）；dblclick 取消单击定时器并打开详情侧栏
      card.addEventListener("click", (ev) => {
        if (ev.target.closest(".cftpk-stw") || ev.target.closest(".cftpk-mini-info")) return;
        clearTimeout(clickTimer);
        clickName = nm;
        clickTimer = setTimeout(() => { clickTimer = 0; toggleSelect(nm); }, 250);
      });
      card.addEventListener("dblclick", (ev) => {
        if (ev.target.closest(".cftpk-stw") || ev.target.closest(".cftpk-mini-info")) return;
        if (clickTimer && clickName === nm) { clearTimeout(clickTimer); clickTimer = 0; }
        openDetail(nm);
      });
      card.addEventListener("contextmenu", (ev) => openCtxMenu(ev, it));
      // 迷你 ℹ：左键点击直接开详情（明确反馈）；hover 300ms 弹大预览面板
      if (mini) {
        mini.addEventListener("click", (ev) => { ev.stopPropagation(); openDetail(nm); });
        mini.addEventListener("mouseenter", () => {
          clearTimeout(hp.closeTimer);
          clearTimeout(hp.openTimer);
          hp.openTimer = setTimeout(() => { hp.openTimer = 0; showLoraPanel(it, mini); }, 300);
        });
        mini.addEventListener("mouseleave", () => {
          clearTimeout(hp.openTimer);
          schedulePanelClose();
        });
      }
      const rng = card.querySelector("[data-st]");
      if (rng) {
        rng.addEventListener("input", () => {
          const e = selMap.get(nm);
          if (e) { e.sm = parseFloat(rng.value); e.sc = e.sm; }
          card.querySelector(".cftpk-stw .v").textContent = "×" + rng.value;
        });
        rng.addEventListener("click", (ev) => ev.stopPropagation());
      }
    });
  }

  function toggleSelect(nm) {
    if (selMap.has(nm)) selMap.delete(nm);
    else selMap.set(nm, { sm: 1, sc: 1 });
    refresh();
  }

  // /cft/detail 按需拉取（打开评论 tab 才调），模块级缓存 + promise 去重；失败只影响评论 tab
  function ensureDetail(name) {
    const c = DETAIL_CACHE.get(name);
    c.promise.then(() => { if (back.isConnected && state.detail === name) renderDetail(); });
    return c;
  }

  // 详情侧栏（v0.5 三 tab：信息 / 提示词 / 评论）。tab 切换只重渲染侧栏、不重拉数据。
  function renderDetail() {
    if (!state.detail) { aside.innerHTML = ""; return; }
    const it = DATA?.items?.find(x => x.name === state.detail);
    if (!it) { state.detail = null; root.classList.remove("with-detail"); aside.innerHTML = ""; return; }
    const nImgs = Math.max(1, it.n_imgs || 0);
    const k = Math.min(state.detailK, nImgs - 1);
    const trunk = String(it.name).replace(/\.[^.]+$/, "");
    const thumb = i => (it.preview || `/cft/preview?p=${nameB64(it.name)}`).replace(/k=\d+$/, "k=" + i);
    const link = it.url || (it.model_id ? "https://civitai.com/models/" + it.model_id : "");
    if (state.detailTab === "comments") ensureDetail(it.name);
    // 评论 tab 角标：拉到数据后显示条数；解析不出但有内容显示 ✓；无归档不显示数字
    let cmtLabel = "";
    const dc = DETAIL_CACHE.peek(it.name);
    if (dc?.status === "ok") {
      const pr = parseComments(dc.data?.comments || "");
      cmtLabel = pr.reviews.length ? ` (${pr.reviews.length})`
        : (String(dc.data?.comments || "").trim() ? " (✓)" : "");
    }
    const tabName = { info: "信息", prompt: "提示词", comments: "评论" };
    const tabBtn = t =>
      `<div class="cftpk-atab${state.detailTab === t ? " on" : ""}" data-tab="${t}">${tabName[t]}${t === "comments" ? esc(cmtLabel) : ""}</div>`;
    const bodyHtml = state.detailTab === "info" ? infoTabHtml(it, k, nImgs, thumb, link)
      : state.detailTab === "prompt" ? promptTabHtml(it)
      : commentsTabHtml(trunk);
    aside.innerHTML = `
      <div class="cftpk-ah"><span class="cftpk-an" title="${esc(it.name)}">${esc(it.display)}</span>
        <span style="font-size:10px;background:${baseColor(it.base)};color:#fff;border-radius:8px;padding:1.5px 7px">${it.nsfw ? "🔞 " : ""}${esc(it.base || "未标记")}</span>
        <span class="cftpk-ax" data-dx>✕</span></div>
      <div class="cftpk-atabs">${tabBtn("info")}${tabBtn("prompt")}${tabBtn("comments")}</div>
      <div class="cftpk-abody">${bodyHtml}</div>`;
    aside.querySelector("[data-dx]").addEventListener("click", () => closeDetailAnimated());
    aside.querySelectorAll("[data-tab]").forEach(t =>
      t.addEventListener("click", () => { state.detailTab = t.dataset.tab; renderDetail(); }));
    aside.querySelectorAll("[data-w]").forEach(w => w.addEventListener("click", () => copyFlash(w, w.dataset.w)));
    if (state.detailTab === "info") bindInfoTab(it);
    else if (state.detailTab === "prompt") bindPromptTab(it);
  }

  // 信息 tab：大图 + 缩略图条 + 元信息 + 触发词 + 标签 + 模型说明（缺失整块隐藏）+ 滑条/选中
  function infoTabHtml(it, k, nImgs, thumb, link) {
    const sel = selMap.has(it.name);
    const v = selMap.get(it.name)?.sm ?? 1;
    return `
      <div class="cftpk-hero">${it.preview
        ? `<img loading="lazy" src="${esc(thumb(k))}" alt="" onerror="this.style.display='none';this.nextElementSibling.style.display='flex'">
           <div style="display:none">${esc(it.display.charAt(0).toUpperCase() || "L")}</div>`
        : esc(it.display.charAt(0).toUpperCase() || "L")}
        ${nImgs > 1 ? `<span class="idx">${k + 1} / ${nImgs}</span>` : ""}</div>
      ${nImgs > 1 ? `<div class="cftpk-thumbs">${Array.from({ length: nImgs }, (_, i) =>
        `<img loading="lazy" class="${i === k ? "cur" : ""}" src="${esc(thumb(i))}" data-k="${i}"
          onerror="this.style.visibility='hidden'">`).join("")}</div>` : ""}
      <div class="cftpk-meta">
        ${originalLabel(it) ? `<span class="k">原名</span><span>${esc(originalLabel(it))}</span>` : ""}
        ${it.creator ? `<span class="k">作者</span><span>${esc(it.creator)}</span>` : ""}
        <span class="k">下载量</span><span>${(it.dl || 0).toLocaleString()}</span>
        <span class="k">大小</span><span>${it.size_mb} MB</span>
        <span class="k">添加于</span><span>${fmtDate(it.mtime)}</span>
        <span class="k">所在目录</span><span title="${esc(it.name)}">${esc(it.nest || "(根目录)")}</span>
        ${it.n_gallery ? `<span class="k">社区精选</span><span>${it.n_gallery} 张（Gallery 归档）</span>` : ""}
        ${link ? `<span class="k">C 站</span><a class="a" href="${esc(link)}" target="_blank" rel="noopener">打开模型页 ↗</a>` : ""}
      </div>
      ${it.words?.length ? `<div class="cftpk-sec"><div class="sk">触发词（点复制）</div>
        ${it.words.map(w => `<span class="cftpk-wword" data-w="${esc(w)}" title="点复制">${esc(w)}</span>`).join("")}</div>` : ""}
      ${it.tags?.length ? `<div class="cftpk-sec"><div class="sk">标签</div>
        ${it.tags.map(t => `<span class="cftpk-chip2">${esc(t)}</span>`).join("")}</div>` : ""}
      ${it.description_zh ? `<div class="cftpk-sec"><div class="sk">模型说明 · 中文翻译</div>
        <div class="cftpk-desc">${esc(it.description_zh)}</div></div>` : ""}
      ${it.description ? `<div class="cftpk-sec"><div class="sk">模型说明（原文 · &lt;主干&gt;.json）<button class="cftpk-tbtn" data-tr-desc>译</button></div>
        <div class="cftpk-desc">${esc(it.description)}</div>
        <div class="cftpk-desc cftpk-zhdst" data-zh-desc hidden></div></div>` : ""}
      <div class="cftpk-act"><input type="range" min="0" max="2" step="0.05" value="${v}" data-dst>
        <span class="v">×${v}</span>
        <button class="cftpk-btn cftpk-btnp" data-dsel>${sel ? "已选 ✓" : "选择"}</button></div>`;
  }

  function bindInfoTab(it) {
    const trBtn = aside.querySelector("[data-tr-desc]");
    if (trBtn) trBtn.addEventListener("click", async () => {
      const dst = aside.querySelector("[data-zh-desc]");
      if (!dst || dst.dataset.busy) return;
      dst.hidden = false;
      dst.dataset.busy = "1";
      dst.textContent = "翻译中…（经桌面端翻译服务）";
      const zh = await translateText(it.description);
      delete dst.dataset.busy;
      dst.textContent = zh
        ? "机器翻译（仅供参考，不改原文 / 不写盘）：" + zh
        : "翻译失败：桌面端未运行或未配置翻译服务（设置 → 翻译）";
    });
    aside.querySelectorAll("[data-k]").forEach(t =>
      t.addEventListener("click", () => { state.detailK = +t.dataset.k; renderDetail(); }));
    const dst = aside.querySelector("[data-dst]");
    dst.addEventListener("input", () => {
      const e = selMap.get(it.name);
      if (e) { e.sm = parseFloat(dst.value); e.sc = e.sm; }
      aside.querySelector(".cftpk-act .v").textContent = "×" + dst.value;
    });
    dst.addEventListener("change", () => refresh());   // 回流主网格滑条
    aside.querySelector("[data-dsel]").addEventListener("click", () => {
      if (selMap.has(it.name)) selMap.delete(it.name);
      else selMap.set(it.name, { sm: 1, sc: 1 });
      refresh();
    });
  }

  // 参考图库用例（/cft/refcases）：该 LoRA 参与生成的收藏图 + 当时的 prompt。按 LoRA 名缓存，
  // 打开提示词 tab 才拉；桌面端离线/无匹配都显式说明，不假装有数据。
  const REFCASES = new Map();   // name -> {status: "loading"|"ok"|"err", data}
  function ensureRefCases(name) {
    if (REFCASES.has(name)) return REFCASES.get(name);
    const entry = { status: "loading", data: null };
    REFCASES.set(name, entry);
    fetch("/cft/refcases?p=" + nameB64(name) + "&limit=12")
      .then(r => r.json())
      .then(d => { entry.status = d?.ok ? "ok" : "err"; entry.data = d; })
      .catch(e => { entry.status = "err"; entry.data = { ok: false, msg: String((e && e.message) || e) }; })
      .finally(() => refreshRefCases(name));
    return entry;
  }
  function refCasesHtml(name) {
    const entry = REFCASES.get(name);
    if (!entry || entry.status === "loading") {
      return `<div class="cftpk-pblock" style="opacity:.7">加载参考图库用例…</div>`;
    }
    const d = entry.data || {};
    if (!d.ok) {
      return `<div class="cftpk-pblock" style="opacity:.7">${esc(d.msg || "桌面端未运行，无法读取参考图库")}</div>`;
    }
    const items = Array.isArray(d.items) ? d.items : [];
    if (!items.length) {
      return `<div class="cftpk-pblock" style="opacity:.7">参考图库里还没有用这个 LoRA 生成的收藏图</div>`;
    }
    return `<div class="cftpk-rcases">${items.map((c, i) => `
      <div class="cftpk-rcase" data-rc="${i}" title="${esc(c.prompt || c.filename || "")}">
        <img loading="lazy" src="/cft/refthumb?p=${nameB64(name)}&id=${encodeURIComponent(c.image_id)}" alt=""
          onerror="this.style.visibility='hidden'">
        <div class="p">${esc(c.prompt || c.filename || "")}</div>
        <button class="ins" data-rcins="${i}">✚ 插入草稿</button>
      </div>`).join("")}</div>`;
  }
  function bindRefCases(name) {
    const items = REFCASES.get(name)?.data?.items || [];
    aside.querySelectorAll("[data-rc]").forEach(el => el.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-rcins]")) return;
      const c = items[+el.dataset.rc];
      if (!c?.prompt) return;
      navigator.clipboard?.writeText(c.prompt)
        .then(() => toast("已复制提示词", String(c.prompt).slice(0, 80), "success"))
        .catch(() => {});
    }));
    aside.querySelectorAll("[data-rcins]").forEach(btn => btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const c = items[+btn.dataset.rcins];
      if (!c?.prompt) return;
      const cur = state.detailDraft.get(name) || "";
      const next = cur.trim() ? cur.replace(/\s+$/, "") + "\n" + c.prompt : c.prompt;
      state.detailDraft.set(name, next);
      const ta = aside.querySelector("[data-draft]");
      if (ta) ta.value = next;
      const pv = aside.querySelector("[data-preview]");
      if (pv) pv.textContent = buildDraft(DATA?.items?.find(x => x.name === name)?.words, next) || "（空草稿）";
      toast("已插入草稿", "来自参考图库用例的提示词", "success");
    }));
  }
  function refreshRefCases(name) {
    if (!back.isConnected || state.detail !== name || state.detailTab !== "prompt") return;
    const box = aside.querySelector("[data-refcases]");
    if (!box) return;
    box.innerHTML = refCasesHtml(name);
    bindRefCases(name);
  }

  // 提示词 tab：触发词 + 激活词 + 草稿（触发词 + 输入主体，按条目记忆）+ 复制/插入 + 参考图库用例
  function promptTabHtml(it) {
    const body = state.detailDraft.get(it.name) || "";
    const hasWords = !!(it.words?.length);
    return `
      ${it.words?.length ? `<div class="cftpk-sec"><div class="sk">触发词（点复制 / 自动拼进草稿）</div>
        ${it.words.map(w => `<span class="cftpk-wword" data-w="${esc(w)}" title="点复制">${esc(w)}</span>`).join("")}</div>` : ""}
      ${it.activation_text ? `<div class="cftpk-sec"><div class="sk">激活词 activation_text</div>
        <div class="cftpk-pblock ok">${esc(it.activation_text)}</div></div>` : ""}
      <div class="cftpk-sec"><div class="sk">提示词草稿（触发词 + 你输入的主体，一键复制）</div>
        <textarea class="cftpk-draft" data-draft placeholder="${hasWords ? "输入主体描述…（触发词会自动拼在前面）" : "输入提示词主体…"}">${esc(body)}</textarea>
        <div class="cftpk-pblock" data-preview style="margin-top:6px">${esc(buildDraft(it.words, body)) || "（空草稿）"}</div>
        <div class="cftpk-pact"><button class="cftpk-pbtn" data-dcopy>📋 复制草稿</button>
          <button class="cftpk-pbtn" data-dinj>✚ 插入正向 CLIPTextEncode</button></div></div>
      <div class="cftpk-sec"><div class="sk">参考图库用例（该 LoRA 参与生成的收藏图）</div>
        <div data-refcases>${refCasesHtml(it.name)}</div></div>`;
  }

  function bindPromptTab(it) {
    const ta = aside.querySelector("[data-draft]");
    const pv = aside.querySelector("[data-preview]");
    if (ta) ta.addEventListener("input", () => {
      state.detailDraft.set(it.name, ta.value);
      if (pv) pv.textContent = buildDraft(it.words, ta.value) || "（空草稿）";
    });
    const cp = aside.querySelector("[data-dcopy]");
    if (cp) cp.addEventListener("click", () => {
      const d = buildDraft(it.words, state.detailDraft.get(it.name) || "");
      if (!d) { toast("草稿为空", "先输入主体描述或确认有触发词"); return; }
      copyFlash(cp, d);
    });
    const inj = aside.querySelector("[data-dinj]");
    if (inj) inj.addEventListener("click", () => {
      const d = buildDraft(it.words, state.detailDraft.get(it.name) || "");
      if (!d) { toast("草稿为空", "先输入主体描述或确认有触发词"); return; }
      injectDraftToPrompt(d);
    });
    ensureRefCases(it.name);
    bindRefCases(it.name);
  }

  // 评论 tab：meta 来源行（抓取时间 / Comments 段结论透明呈现数据质量）+ 评价卡片列表；
  // 解析不出任何评价但原文非空 → 回退 pre 展示原文；无归档 → 提示桌面端可更新
  function commentsTabHtml(trunk) {
    const dc = DETAIL_CACHE.peek(state.detail);
    if (!dc || dc.status === "loading") return `<div class="cftpk-cwait">评论加载中…</div>`;
    if (dc.status === "err") {
      return `<div class="cftpk-cerr">评论加载失败：${esc(dc.err)}<br>不影响信息 / 提示词 tab，稍后重开详情可重试。</div>`;
    }
    const raw = String(dc.data?.comments || "");
    const p = parseComments(raw);
    const bits = [`来源：${esc(trunk)}_评论.txt`];
    if (p.fetchTime) bits.push(`${esc(p.fetchTime)} 桌面端归档`);
    bits.push(`评价 ${p.reviews.length} 条`);
    if (p.conclusions.length) bits.push(`评论段：${esc(p.conclusions[0])}`);
    let html = `<div class="cftpk-cmeta">${bits.join(" · ")}</div>`;
    if (!raw.trim()) {
      html += `<div class="cftpk-cempty">本模型无归档评论。<br>桌面端对它执行「重新下载 / 修复评论」后，重开详情即可看到。</div>`;
    } else if (!p.reviews.length) {
      // 归档结构不认识（解析不出任何评价）→ 回退原文展示，不丢信息
      html += `<pre class="cftpk-craw">${esc(raw)}</pre>`;
    } else {
      html += p.reviews.map(r => {
        const s = r.score == null ? null : Math.max(0, Math.min(5, r.score));
        const stars = s == null ? "" : `<span class="cftpk-stars">${"★".repeat(s)}${"☆".repeat(5 - s)}</span>`;
        const rec = r.rec === true ? `<span class="cftpk-rec y">推荐</span>`
          : r.rec === false ? `<span class="cftpk-rec">不推荐</span>` : "";
        const yr = r.year ? `<span class="cftpk-cs2">${esc(r.year)}</span>` : "";
        const tx = r.text ? `<div class="cftpk-ct">${esc(r.text)}</div>` : "";
        return `<div class="cftpk-crev"><div class="cu"><b>${esc(r.user)}</b>${stars}${rec}${yr}</div>${tx}</div>`;
      }).join("");
    }
    return html;
  }

  // 触发词链路：已选 LoRA 的 trainedWords ①随条目写入 loras_json（words 字段，数据自描述，
  // AI 读工作流即得触发词）②勾选「🎯 触发词」时追加进正向 CLIPTextEncode（缺失才插，不重复）。
  // 返回合并去重后的触发词列表，供插入提示词用。
  function enrichListWithWords(list) {
    const byName = new Map((DATA?.items || []).map(it => [it.name, it]));
    const seen = new Set();
    const allWords = [];
    for (const e of list) {
      const it = byName.get(e.name);
      if (it?.words?.length) e.words = it.words.slice(0, 8);
      for (const w of (it?.words || [])) {
        const k = w.toLowerCase();
        if (!seen.has(k)) { seen.add(k); allWords.push(w); }
      }
    }
    return allWords;
  }

  // 找图上有内容的正向 CLIPTextEncode（优先挑已有内容的；全是空的退第一个）
  function findPromptTarget() {
    const encs = (app.graph?._nodes || []).filter(n => n.type === "CLIPTextEncode");
    const target = encs.find(n => String(n.widgets?.find(w => w.name === "text")?.value || "").trim()) || encs[0];
    const tw = target?.widgets?.find(w => w.name === "text");
    return { target, tw };
  }

  function injectWordsToPrompt(words) {
    if (!words.length) return;
    const { target, tw } = findPromptTarget();
    if (!tw) { toast("没找到 CLIPTextEncode", "触发词未插入，请手动补到提示词里"); return; }
    const cur = String(tw.value || "");
    const curLow = cur.toLowerCase();
    const missing = words.filter(x => !curLow.includes(x.toLowerCase()));
    if (!missing.length) return;
    tw.value = (cur.trim() ? cur.trim().replace(/,\s*$/, "") + ", " : "") + missing.join(", ");
    target.onResize?.(target.size);
    app.graph.setDirtyCanvas(true, true);
    toast("已插入触发词", `→ CLIPTextEncode #${target.id}：${missing.join("，")}`);
  }

  // 详情页「插入草稿」：把整段草稿追加进目标文本节点；已存在（整段子串命中）不重复插入
  function injectDraftToPrompt(draft) {
    const d = String(draft || "").trim();
    if (!d) return;
    const { target, tw } = findPromptTarget();
    if (!tw) { toast("没找到 CLIPTextEncode", "草稿未插入，请手动补到提示词里"); return; }
    const cur = String(tw.value || "");
    if (cur.toLowerCase().includes(d.toLowerCase())) {
      toast("草稿已在提示词里", `CLIPTextEncode #${target.id} 未重复插入`);
      return;
    }
    tw.value = (cur.trim() ? cur.trim().replace(/,\s*$/, "") + ", " : "") + d;
    target.onResize?.(target.size);
    app.graph.setDirtyCanvas(true, true);
    toast("已插入提示词草稿", `→ CLIPTextEncode #${target.id}：${d.slice(0, 60)}${d.length > 60 ? "…" : ""}`, "success");
  }

  const injBox = root.querySelector("[data-inj]");
  injBox.checked = injWordsPref();
  injBox.addEventListener("change", () => saveInjWordsPref(injBox.checked));

  // 触发词冲突：同一触发词来自多个 LoRA 时提示（不改用户选择，只说明事实）。
  function duplicateWords(list) {
    const owners = new Map();
    for (const e of list) {
      for (const w of (e.words || [])) {
        const k = String(w).toLowerCase();
        if (!owners.has(k)) owners.set(k, []);
        owners.get(k).push(e.name);
      }
    }
    return [...owners.entries()].filter(([, names]) => new Set(names).size > 1);
  }

  function finalize(list, send) {
    const words = enrichListWithWords(list);
    const dupes = duplicateWords(list);
    if (dupes.length) {
      const [word, names] = dupes[0];
      toast("触发词重复：" + word,
        `${new Set(names).size} 个 LoRA 共用这个触发词，可能互相干扰` +
        (dupes.length > 1 ? `；另有 ${dupes.length - 1} 组` : ""), "warn");
    }
    if (injBox.checked) injectWordsToPrompt(words);
    rememberRecent(list.map(x => x.name));
    send(list);
    close();
  }
  root.querySelector("[data-apply]").addEventListener("click", () => {
    finalize([...selMap.entries()].map(([name, v]) => ({ name, sm: v.sm, sc: v.sc, on: true })),
      (list) => onApply?.(list));
  });
  root.querySelector("[data-exp]").addEventListener("click", () => {
    const list = [...selMap.entries()].map(([name, v]) => ({ name, sm: v.sm, sc: v.sc, on: true }));
    if (!list.length) return;
    try { finalize(list, (l) => onExpand?.(l)); }
    catch (e) { console.error("[cft-lora-picker] 展开失败", e); }
  });
  root.querySelector(".cftpk-clear").addEventListener("click", () => { selMap.clear(); refresh(); });
  root.querySelector("[data-q]").addEventListener("input", function () { state.q = this.value; refresh(); });

  try {
    const data = await loadData(false);
    if (!data?.ok) throw new Error(data?.msg || "接口不可用");
    // 底模预筛：按节点上游 loader 的模型文件名猜 baseModel，命中才预选
    presetBase = guessBase(baseHint, data.items);
    if (presetBase) state.base = presetBase;
    // 节点里已有的 LoRA 如果库里找不到（比如外部手动放的文件），也保留在已选中
    refresh();
  } catch (e) {
    grid.innerHTML = `<div class="cftpk-empty">加载失败：${esc(String(e))}<br>请确认 ComfyUI 控制台里 cft-lora-picker 路由已注册</div>`;
  }
  app.graph?.setDirtyCanvas?.(true, true);
}

export function pickerOpen() { return overlay != null; }

// 供节点 chips 悬停预览卡用：拿 /cft/loras 缓存（30s TTL，无则拉一次）
export async function ensurePickerData() {
  try { return await loadData(false); } catch { return null; }
}
