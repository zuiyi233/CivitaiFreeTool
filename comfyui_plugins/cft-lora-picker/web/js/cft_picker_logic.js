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
