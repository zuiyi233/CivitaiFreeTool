// cft-image-picker 纯逻辑模块（v0.2.1 抽出）：不碰 DOM、不 import app——
// 供 cft_img_picker.js 引用，也被 node 离线单测动态 import 断言。
// hover 大预览面板的尺寸 clamp / 视口翻转定位 / 右键菜单定位、
// 按数据源（reference / media / input）适配的面板元信息行、📂 可见性判定、提示词截断。

// 面板尺寸：660×500 目标档（1080p 放得下），视口不够时按 视口-2*margin 压缩，且不低于 min 档。
export function clampPanelSize(vw, vh, maxW = 660, maxH = 500, minW = 320, minH = 280, margin = 12) {
  const w = Math.max(minW, Math.min(maxW, vw - margin * 2));
  const h = Math.max(minH, Math.min(maxH, vh - margin * 2));
  return { w: Math.round(w), h: Math.round(h) };
}

// 面板定位：默认贴锚点右侧 gap 处；右缘放不下翻到锚点左侧；翻左仍放不下则右对齐视口；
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

// 📂 只对「有真实本地绝对路径」的条目显示：media 桌面端回填绝对路径；reference 视桌面端返回而定；
// input 项的 path 是 input 相对名（resolve 前不是真实路径），不显示 📂。
export function hasRevealPath(it) {
  if (!it || (it.src !== "media" && it.src !== "reference")) return false;
  const p = String(it.path || "").trim();
  return /^[a-z]:[\\/]/i.test(p) || p.startsWith("\\\\") || p.startsWith("/");
}

// 右键菜单「复制提示词」用的截断（设计稿规定 prompt 截 200）
export function copySnippet(text, max = 200) {
  const s = String(text ?? "").trim();
  return s.length > max ? s.slice(0, max) + "…" : s;
}

// hover 面板右栏元信息行（kgrid）：按数据源适配（任务稿 B2）。
// 返回 [{k, v}]；prompt/negative/loras/标签等长内容由调用方单独渲染，不进这里。
export function panelMetaRows(it) {
  if (!it) return [];
  if (it.src === "reference") {
    const rows = [["集合", String(it.collection || "—")]];
    if (it.base_model) rows.push(["底模", String(it.base_model)]);
    if (it.ratio) rows.push(["比例", String(it.ratio)]);
    if (it.width && it.height) rows.push(["尺寸", `${it.width}×${it.height}`]);
    if (it.starred) rows.push(["收藏", "⭐"]);
    if (it.username) rows.push(["作者", String(it.username)]);
    return rows;
  }
  if (it.src === "media") {
    const rows = [["类型", it.kind === "video" ? "视频" : "图片"]];
    if (it.width && it.height) rows.push(["尺寸", `${it.width}×${it.height}`]);
    if (it.duration != null && it.duration !== "") rows.push(["时长", `${Number(it.duration).toFixed(1)}s`]);
    rows.push(["目录", String(it.dir_path || "（根目录）")]);
    if (it.checkpoint) rows.push(["checkpoint", String(it.checkpoint)]);
    return rows;
  }
  if (it.src === "output") {
    const rows = [["文件名", String(it.filename || it.label || "?")]];
    if (it.width && it.height) rows.push(["尺寸", `${it.width}×${it.height}`]);
    if (Number(it.size) > 0) rows.push(["大小", `${(Number(it.size) / 1048576).toFixed(2)} MB`]);
    if (Number(it.mtime) > 0) rows.push(["修改时间", new Date(Number(it.mtime) * 1000).toLocaleString()]);
    return rows;
  }
  // input：文件名 / 尺寸（未知则不显示该行）
  const rows = [["文件名", String(it.filename || it.label || "?")]];
  if (it.width && it.height) rows.push(["尺寸", `${it.width}×${it.height}`]);
  return rows;
}
