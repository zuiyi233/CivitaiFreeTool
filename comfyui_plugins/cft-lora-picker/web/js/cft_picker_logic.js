// cft-lora-picker 纯逻辑模块（v0.6.0 抽出）：不碰 DOM、不 import app——
// 供 cft_lora_picker.js 引用，也被 node 离线单测动态 import 断言。
// hover 大预览面板的尺寸 clamp 与视口翻转定位、右键菜单定位、/cft/detail 缓存去重、nameB64 编码。

// 面板尺寸：660×500 目标档（1080p 放得下），视口不够时按 视口-2*margin 压缩，且不低于 min 档。
export function clampPanelSize(vw, vh, maxW = 660, maxH = 500, minW = 320, minH = 280, margin = 12) {
  const w = Math.max(minW, Math.min(maxW, vw - margin * 2));
  const h = Math.max(minH, Math.min(maxH, vh - margin * 2));
  return { w: Math.round(w), h: Math.round(h) };
}

// 面板定位（写法对齐 cft_lora_stack.js showHoverCard 的翻转规则）：
// 默认贴锚点右侧 gap 处；右缘放不下翻到锚点左侧；翻左仍放不下则右对齐视口；
// 上下按锚点顶对齐，下缘溢出上收，最后 clamp 在视口内。anchor = {left, top, right}。
export function computePanelPosition(anchor, pw, ph, vw, vh, gap = 8, margin = 8) {
  let left = anchor.right + gap;
  if (left + pw > vw - margin) left = Math.max(margin, anchor.left - pw - gap);
  if (left + pw > vw - margin) left = Math.max(margin, vw - pw - margin);
  let top = anchor.top;
  if (top + ph > vh - margin) top = Math.max(margin, vh - ph - margin);
  return { left: Math.round(Math.max(margin, left)), top: Math.round(Math.max(margin, top)) };
}

// 右键菜单定位：near 鼠标点，右/下缘溢出时向内收。
export function clampCtxMenu(x, y, w, h, vw, vh, margin = 8) {
  return {
    left: Math.round(Math.max(margin, Math.min(x, vw - w - margin))),
    top: Math.round(Math.max(margin, Math.min(y, vh - h - margin))),
  };
}

// /cft/detail 缓存：按 name 记 {status, data, err, promise}，promise 去重（并发同名只发一次请求）。
// fetcher(name) 返回解析好的 data（可 throw）。模块级缓存跨弹窗存活 → 同一模型第二次开秒开。
export function createDetailCache(fetcher) {
  const map = new Map();
  function get(name) {
    let c = map.get(name);
    if (!c) {
      c = { status: "loading", data: null, err: null, promise: null };
      c.promise = Promise.resolve().then(() => fetcher(name))
        .then(d => { c.status = "ok"; c.data = d; return c; })
        .catch(e => { c.status = "err"; c.err = String((e && e.message) || e); return c; });
      map.set(name, c);
    }
    return c;
  }
  return { get, peek: name => map.get(name) || null };
}

// 条目名 → URL 安全 base64（/cft/detail、/cft/preview、/cft/reveal 的 p 参数契约）
export function nameB64(s) {
  return btoa(unescape(encodeURIComponent(String(s ?? ""))))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// ===== v0.7.0 新增：画布引用分析 + 列表重排 + 键盘导航 + 最近使用（都是纯函数，node 单测直接断言）=====

// 引用名归一化键：去路径/权重扩展名/量化后缀，分隔符统一成空格，大小写不敏感。
export function aliasKey(value) {
  let text = String(value || "").replace(/\\/g, "/").split("/").pop() || "";
  text = text.replace(/\.(safetensors|ckpt|pt|pth|bin|gguf|onnx|sft)$/i, "");
  text = text.replace(/(?:[-_. ](?:fp16|fp32|fp8|bf16|int8|int4|pruned|noema|ema))+$/i, "");
  text = text.replace(/[_-]+/g, " ");
  return text.replace(/\s+/g, " ").trim().toLowerCase();
}

// 名字 → 本地相对路径集合：当前文件名、C 站名、原始下载名、中文名与侧车里的全部别名。
export function buildAliasLookup(items) {
  const map = new Map();
  for (const it of items || []) {
    if (!it?.name) continue;
    const rel = String(it.name).replace(/\\/g, "/");
    const values = [it.name, it.display, it.file, it.name_zh, it.display_zh].concat(it.aliases || []);
    for (const value of values) {
      const key = aliasKey(value);
      if (!key) continue;
      if (!map.has(key)) map.set(key, new Set());
      map.get(key).add(rel);
    }
  }
  return map;
}

// 画布上的 lora_name 引用体检：
//   fixable   —— 本地没有同名文件，但对照名唯一命中一个本地文件（可一键修复）
//   ambiguous —— 对照名命中多个本地文件（不替你选）
//   missing   —— 本地确实没有（插件无法补全，需要桌面端下载或手动放置）
// 按引用名去重；纯数据进出，不碰 DOM、不改节点。
export function analyzeLoraRefs(nodes, items) {
  const valid = new Set();
  for (const it of items || []) {
    const name = String(it?.name || "").replace(/\\/g, "/");
    if (name) valid.add(name);
  }
  const lookup = buildAliasLookup(items);
  const fixable = [], ambiguous = [], missing = [];
  const seen = new Set();
  for (const node of nodes || []) {
    for (const w of node?.widgets || []) {
      if (w?.name !== "lora_name") continue;
      const cur = String(w.value ?? "").trim();
      if (!cur) continue;
      const rel = cur.replace(/\\/g, "/");
      if (valid.has(rel) || seen.has(rel)) continue;
      seen.add(rel);
      const hits = Array.from(lookup.get(aliasKey(cur)) || []);
      if (hits.length === 1) fixable.push({ ref: cur, to: hits[0] });
      else if (hits.length > 1) ambiguous.push({ ref: cur, hits });
      else missing.push(cur);
    }
  }
  return { fixable, ambiguous, missing };
}

// 列表重排：把 from 移到 to（to 是移除后的最终下标，越界自动夹到两端）。
export function moveEntry(list, from, to) {
  const out = Array.isArray(list) ? list.slice() : [];
  if (out.length < 2) return out;
  const a = Number(from), b = Number(to);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return out;
  const i = Math.max(0, Math.min(out.length - 1, Math.trunc(a)));
  const j = Math.max(0, Math.min(out.length - 1, Math.trunc(b)));
  if (i === j) return out;
  const [item] = out.splice(i, 1);
  out.splice(j, 0, item);
  return out;
}

// 网格键盘导航：方向键按列数跳，Home/End 到首尾；越界夹在列表内。
export function stepGridIndex(index, cols, total, key) {
  if (!total) return -1;
  const c = Math.max(1, Math.trunc(Number(cols) || 1));
  const i = Number.isFinite(Number(index)) ? Math.max(0, Math.min(total - 1, Math.trunc(Number(index)))) : 0;
  let next = i;
  if (key === "ArrowRight") next = i + 1;
  else if (key === "ArrowLeft") next = i - 1;
  else if (key === "ArrowDown") next = i + c;
  else if (key === "ArrowUp") next = i - c;
  else if (key === "Home") next = 0;
  else if (key === "End") next = total - 1;
  else return i;
  return Math.max(0, Math.min(total - 1, next));
}

// 按「最近使用」排序：order 是最近用过的名字（最近的在前），没用过的按名字排在后面。
export function sortByRecent(items, order) {
  const rank = new Map();
  for (const raw of order || []) {
    const name = String(raw || "").replace(/\\/g, "/");
    if (name && !rank.has(name)) rank.set(name, rank.size);
  }
  return (items || []).slice().sort((a, b) => {
    const ra = rank.has(String(a.name)) ? rank.get(String(a.name)) : Number.MAX_SAFE_INTEGER;
    const rb = rank.has(String(b.name)) ? rank.get(String(b.name)) : Number.MAX_SAFE_INTEGER;
    return ra - rb || String(a.name).localeCompare(String(b.name));
  });
}
