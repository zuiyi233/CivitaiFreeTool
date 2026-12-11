// CftLoraStack 节点前端：把 loras_json 字符串 widget 换成 DOM widget，
// 渲染已选 LoRA chips（名称 + 强度 + 删除），并提供「从库中选择」「展开为标准链」入口；
// 展开时给链上 LoraLoader 打 cft_expanded 标记，右键链上任一节点可收回为堆栈。
// 序列化仍然走 loras_json（字符串），后端 nodes.py 是唯一事实消费者。
// 注意：文件在 web/js/ 子目录时 app 必须三级向上（../../../scripts/app.js），
// 经典的两级向上会落到 /extensions/scripts/ 404；同级包 ANIMA_BOOSTER / BSS_FLSampler 同款。
import { app } from "../../../scripts/app.js";
import { openPicker, ensurePickerData } from "./cft_lora_picker.js";
import { aliasKey, analyzeLoraRefs, moveEntry } from "./cft_picker_logic.js";

// 节点里的 chips 只显示英文 lora_name，导入别人的工作流时对不上中文库。
// 这里缓存「lora_name → 中文显示名」，数据到达后重绘一次；写回工作流的仍是英文 name。
function displayLabel(it) {
  return it.display_zh || (it.display && it.display !== it.file ? it.display : it.file);
}
function originalLabel(it) {
  const label = displayLabel(it);
  const original = it.display || it.file || it.name;
  return original && original !== label ? original : "";
}
let NAME_LABELS = new Map();
let NAME_LABEL_SIG = "";
function renderAll() {
  for (const n of app.graph?._nodes || []) {
    try { n.__cftRender?.(); } catch (_) { }
  }
}
let NAME_REFRESH_AT = 0;
function refreshNameLabels() {
  const now = Date.now();
  if (now - NAME_REFRESH_AT < 3000) return;   // 多个堆栈同时创建时只取一次库
  NAME_REFRESH_AT = now;
  ensurePickerData().then((d) => {
    const next = new Map();
    for (const it of d?.items || []) {
      if (!it?.name) continue;
      next.set(String(it.name).replace(/\\/g, "/"), displayLabel(it));
    }
    const sig = next.size + "|" + Array.from(next).map(([k, v]) => k + "=" + v).join("|");
    if (sig === NAME_LABEL_SIG) return;
    NAME_LABEL_SIG = sig;
    NAME_LABELS = next;
    renderAll();
  }).catch(() => {});
}

const ACCENT = "#e05252";

// 这些节点只透传/改强度，不是底模来源——上溯时跳过其 widget 继续找
const LORA_PASSTHROUGH = new Set(["LoraLoader", "LoraLoaderModelOnly", "CftLoraStack", "CftLoraStack-legacy"]);

// 沿 MODEL 输入链向上找底模文件名（UNETLoader/CheckpointLoaderSimple 等的 *_name widget）
function findModelFile(node) {
  const graph = app.graph;
  const seen = new Set();
  let n = node;
  while (n && n.id != null && !seen.has(n.id)) {
    seen.add(n.id);
    if (!LORA_PASSTHROUGH.has(n.type)) {
      const w = (n.widgets || []).find(x =>
        /name$/i.test(String(x.name || "")) && /\.(safetensors|gguf|sft)$/i.test(String(x.value ?? "")));
      if (w) return String(w.value);
    }
    const inp = (n.inputs || []).find(i => i.type === "MODEL");
    const link = inp?.link != null ? graph._links[inp.link] : null;
    n = link ? graph.getNodeById(link.origin_id) : null;
  }
  return "";
}

const CSS = `
.cft-ls { display: flex; flex-direction: column; gap: 5px; padding: 2px 4px;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 11.5px; }
.cft-ls-list { display: flex; flex-direction: column; gap: 4px; max-height: 168px; overflow-y: auto; }
.cft-ls-chip { display: flex; align-items: center; gap: 5px; padding: 3px 7px; border-radius: 5px;
  background: rgba(128,128,128,.14); border: 1px solid rgba(128,128,128,.28); }
.cft-ls-chip.off { opacity: .45; }
.cft-ls-chip:focus-visible { outline: 1.5px solid #e05252; outline-offset: 1px; }
.cft-ls-chip.dragging { opacity: .35; }
.cft-ls-chip.drop-before { box-shadow: inset 0 2px 0 #e05252; }
.cft-ls-chip.drop-after { box-shadow: inset 0 -2px 0 #e05252; }
.cft-ls-chip .ord { font-size: 9.5px; opacity: .45; min-width: 13px; text-align: right;
  font-variant-numeric: tabular-nums; cursor: grab; }
.cft-ls-chip .nm { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  cursor: pointer; }
.cft-ls-chip .nm:hover { color: ${ACCENT}; }
.cft-ls-chip input.st { width: 52px; padding: 1px 3px; font-size: 11px; text-align: right;
  background: rgba(0,0,0,.25); color: inherit; border: 1px solid rgba(128,128,128,.35);
  border-radius: 4px; outline: none; }
.cft-ls-chip .del { cursor: pointer; opacity: .5; border: none; background: none; color: inherit;
  font-size: 11px; padding: 0 2px; }
.cft-ls-chip .del:hover { opacity: 1; color: ${ACCENT}; }
.cft-ls-chip .tgl { cursor: pointer; opacity: .55; border: none; background: none; color: inherit;
  font-size: 10px; padding: 0 1px; }
.cft-ls-chip .tgl:hover { opacity: 1; }
.cft-ls-empty { opacity: .5; padding: 4px 2px; }
.cft-ls-foot { display: flex; gap: 6px; }
.cft-ls-foot button { flex: 1; padding: 5px 4px; font-size: 11px; border-radius: 5px; cursor: pointer;
  border: 1px solid rgba(128,128,128,.4); background: rgba(128,128,128,.12); color: inherit; }
.cft-ls-foot button:hover { border-color: ${ACCENT}; color: ${ACCENT}; }

/* chips 悬停浮动预览卡（恢复桌面端同款：封面 + 说明 + 触发词） */
.cft-hc { position: fixed; z-index: 100001; width: 280px; background: #232329; color: #e8e8ec;
  border: 1px solid #4a4a58; border-radius: 10px; box-shadow: 0 14px 40px rgba(0,0,0,.6);
  overflow: hidden; pointer-events: none;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 12px; }
.cft-hc img { width: 100%; aspect-ratio: 4/3; object-fit: cover; display: block; background: #17171a; }
.cft-hc .ph { width: 100%; aspect-ratio: 4/3; display: flex; align-items: center; justify-content: center;
  font-size: 30px; font-weight: 600; color: rgba(255,255,255,.85); }
.cft-hc .hc { padding: 8px 10px 9px; }
.cft-hc .hn { font-size: 12.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cft-hc .hb { font-size: 10.5px; opacity: .65; margin-top: 3px; line-height: 1.5; }
.cft-hc .hw { margin-top: 6px; display: flex; flex-wrap: wrap; gap: 4px; }
.cft-hc .hw span { font-size: 10.5px; background: rgba(224,82,82,.16); border: 1px solid rgba(224,82,82,.4);
  color: #ff9d9d; border-radius: 5px; padding: 1.5px 7px; }

/* 工作流体检横幅：加载工作流后提示对不上的 LoRA 引用，显式动作、不静默改节点 */
.cft-wf-banner { position: fixed; left: 12px; bottom: 84px; z-index: 9998; display: flex;
  align-items: center; gap: 8px; padding: 7px 10px; border-radius: 8px;
  background: #2a2a31; color: #e8e8ec; border: 1px solid #4a4a58;
  box-shadow: 0 8px 24px rgba(0,0,0,.45); font-size: 12px;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; }
.cft-wf-banner .dot { width: 7px; height: 7px; border-radius: 50%; background: #e05252; flex: none; }
.cft-wf-banner .txt b { font-weight: 600; }
.cft-wf-banner button { font-size: 11px; padding: 3px 8px; border-radius: 5px; cursor: pointer;
  color: inherit; border: 1px solid rgba(128,128,128,.45); background: rgba(128,128,128,.15); }
.cft-wf-banner button:hover { border-color: #e05252; }
.cft-wf-banner button.fix { border-color: #e05252; background: #e05252; color: #fff; }
.cft-wf-banner button.x { border: none; background: none; opacity: .6; padding: 2px 4px; }
.cft-wf-banner button.x:hover { opacity: 1; }
`;

let styleInjected = false;
function injectStyle() {
  if (styleInjected) return;
  const st = document.createElement("style");
  st.textContent = CSS;
  document.head.appendChild(st);
  styleInjected = true;
}

function toast(summary, detail) {
  try { app.extensionManager.toast.add({ severity: "info", summary, detail: detail || "", life: 4000 }); }
  catch { console.log("[cft-lora-picker]", summary, detail || ""); }
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

// ===== chips 悬停浮动预览卡 =====
let hoverEl = null;
let hoverToken = 0;

function hideHoverCard() {
  hoverToken++;
  if (hoverEl) { hoverEl.remove(); hoverEl = null; }
}

async function showHoverCard(anchor, rawName) {
  hideHoverCard();
  const token = ++hoverToken;
  const name = String(rawName || "").replace(/\\/g, "/");
  const card = document.createElement("div");
  card.className = "cft-hc";
  const safeName = esc(name);
  const shortName = esc(name.split("/").pop());
  card.innerHTML = `<div class="hc"><div class="hn" title="${safeName}">${shortName}</div>
    <div class="hb">读取库信息…</div></div>`;
  document.body.appendChild(card);
  hoverEl = card;
  // 定位：贴锚点元素右下方，右溢出翻到左侧，上下 clamp 在视口内
  const r = anchor.getBoundingClientRect();
  const W = 280, H = 260;
  let x = r.right + 8;
  if (x + W > window.innerWidth - 8) x = Math.max(8, r.left - W - 8);
  let y = Math.min(Math.max(8, r.top), window.innerHeight - H - 8);
  card.style.left = x + "px";
  card.style.top = y + "px";

  const d = await ensurePickerData();
  if (token !== hoverToken || !hoverEl) return;
  const it = d?.items?.find(x => String(x.name || "").replace(/\\/g, "/") === name);
  if (!it) {
    card.innerHTML = `<div class="hc"><div class="hn" title="${safeName}">${shortName}</div>
      <div class="hb">库里未收录（无侧车元数据）</div></div>`;
    return;
  }
  const label = displayLabel(it);
  const original = originalLabel(it);
  const safeLabel = esc(label);
  const initial = esc(label.charAt(0).toUpperCase() || "L");
  const meta = [it.base || "未标记", it.creator ? "by " + it.creator : "",
    `⬇ ${(it.dl || 0).toLocaleString()}`, `${it.size_mb} MB`, `目录：${it.nest || "(根目录)"}`]
    .filter(Boolean).map(esc).join(" · ");
  const words = it.words?.length
    ? `<div class="hw">${it.words.map(w => `<span>${esc(w)}</span>`).join("")}</div>` : "";
  card.innerHTML = `${it.preview
    ? `<img loading="lazy" src="${esc(it.preview)}" alt="" onerror="this.outerHTML='<div class=&quot;ph&quot;>L</div>'">`
    : `<div class="ph">${initial}</div>`}
    <div class="hc"><div class="hn" title="${esc(original ? label + " · " + original : label)}">${safeLabel}</div>
      <div class="hb">${meta}</div>${words}</div>`;
}

function parseList(s) {
  try {
    const v = JSON.parse(typeof s === "string" ? s || "[]" : "[]");
    return Array.isArray(v) ? v : [];
  } catch { return []; }
}

function expandChain(node, list) {
  const graph = app.graph;
  const active = list.filter(e => e && e.name && e.on !== false);
  if (!active.length) { toast("没有可展开的 LoRA", "先从库中选择至少一个"); return; }
  const modelLink = node.inputs[0].link != null ? graph._links[node.inputs[0].link] : null;
  const clipLink = node.inputs[1].link != null ? graph._links[node.inputs[1].link] : null;
  const modelSrc = modelLink ? graph.getNodeById(modelLink.origin_id) : null;
  const clipSrc = clipLink ? graph.getNodeById(clipLink.origin_id) : null;

  const made = [];
  active.forEach((e, i) => {
    const n = LiteGraph.createNode("LoraLoader");
    if (!n) throw new Error("无法创建 LoraLoader 节点");
    graph.add(n);
    n.pos = [node.pos[0] - 300, node.pos[1] + i * 140];
    n.title = "LoRA " + (i + 1) + "（CFT 展开）";
    // cft_expanded 随 properties 序列化进工作流，重载后仍可被 collapseToStack 识别收回
    n.properties = Object.assign({}, n.properties, { cft_expanded: true });
    const byName = (nm) => n.widgets.find(w => w.name === nm);
    byName("lora_name").value = e.name;
    byName("strength_model").value = e.sm ?? 1;
    byName("strength_clip").value = e.sc ?? e.sm ?? 1;
    made.push(n);
  });

  if (modelLink) node.disconnectInput(0);
  if (clipLink) node.disconnectInput(1);
  made.forEach((n, i) => {
    if (i === 0) {
      if (modelSrc) modelSrc.connect(modelLink.origin_slot, n, 0);
      if (clipSrc) clipSrc.connect(clipLink.origin_slot, n, 1);
    } else {
      made[i - 1].connect(0, n, 0);
      made[i - 1].connect(1, n, 1);
    }
  });

  const last = made[made.length - 1];
  for (const slot of [0, 1]) {
    const links = (node.outputs[slot]?.links || []).slice();
    for (const lid of links) {
      const link = graph._links[lid];
      const target = link && graph.getNodeById(link.target_id);
      if (!target) continue;
      last.connect(slot, target, link.target_slot);
      node.disconnectOutput(slot, target);
    }
  }
  graph.remove(node);
  graph.setDirtyCanvas(true, true);
  toast("已展开为标准 LoraLoader 链", `${made.length} 个节点，工作流不再依赖本插件；右键链上任一 LoRA 节点可收回`);
}

// 收回：把 expandChain 铺开的 LoraLoader 串联链（properties.cft_expanded 标记）合并回一个
// CftLoraStack 节点。只收连续串联段：从右键节点沿 MODEL 输入向前、沿 MODEL 输出向后扩展，
// 遇非标记节点 / 断线 / 分叉（MODEL 输出连线数 ≠ 1）即停——用户手动改过的部分保持原样，
// 不在链内的已标记节点右键它自己还能继续收。
function collapseToStack(node) {
  const graph = app.graph;
  const isMarked = (n) => !!n && n.type === "LoraLoader" && !!n.properties?.cft_expanded;

  const chain = [node];
  const seen = new Set([node.id]);
  let head = node;
  for (;;) {
    const inp = (head.inputs || []).find(i => i.type === "MODEL");
    const link = inp && inp.link != null ? graph._links[inp.link] : null;
    const up = link ? graph.getNodeById(link.origin_id) : null;
    if (!isMarked(up) || seen.has(up.id)) break;   // seen 防手接线成环时死循环
    seen.add(up.id);
    chain.unshift(up);
    head = up;
  }
  let tail = node;
  for (;;) {
    const lids = ((tail.outputs || []).find(o => o.type === "MODEL")?.links) || [];
    if (lids.length !== 1) break;
    const link = graph._links[lids[0]];
    const dn = link ? graph.getNodeById(link.target_id) : null;
    if (!isMarked(dn) || seen.has(dn.id)) break;
    seen.add(dn.id);
    chain.push(dn);
    tail = dn;
  }

  // 按链序收集现值（强度以链上 widget 为准）；空名显式报错，由菜单回调 toast
  const loras = chain.map(n => {
    const wv = (nm) => (n.widgets || []).find(w => w.name === nm)?.value;
    const name = String(wv("lora_name") || "").trim();
    if (!name) throw new Error("链上节点 #" + n.id + " 缺少有效的 lora_name");
    const sm = parseFloat(wv("strength_model"));
    const sc = parseFloat(wv("strength_clip"));
    return { name, sm: isFinite(sm) ? sm : 1, sc: isFinite(sc) ? sc : 1, on: true };
  });

  // 重接快照（先拍后删）：链首原上游 + 所有链节点指向链外的输出（中间分叉也不丢；
  // 指向链内其他成员的连线随节点一起消失，由 stack 的直通输出取代）
  const inChain = new Set(chain.map(n => n.id));
  const inWires = [], outWires = [];
  for (const type of ["MODEL", "CLIP"]) {
    const inp = (head.inputs || []).find(i => i.type === type);
    const link = inp && inp.link != null ? graph._links[inp.link] : null;
    const src = link ? graph.getNodeById(link.origin_id) : null;
    if (src) inWires.push({ type, src, srcSlot: link.origin_slot });
  }
  for (const n of chain) {
    for (const out of (n.outputs || [])) {
      for (const lid of (out.links || []).slice()) {
        const link = graph._links[lid];
        const target = link && graph.getNodeById(link.target_id);
        if (!target || inChain.has(target.id)) continue;
        outWires.push({ type: out.type, target, targetSlot: link.target_slot });
      }
    }
  }

  const stack = LiteGraph.createNode("CftLoraStack");
  if (!stack) throw new Error("无法创建 CftLoraStack 节点（插件未加载？）");
  stack.pos = [head.pos[0], head.pos[1]];
  graph.add(stack);
  const sw = (stack.widgets || []).find(w => w.name === "loras_json");
  if (!sw) { graph.remove(stack); throw new Error("CftLoraStack 缺少 loras_json widget"); }
  sw.value = JSON.stringify(loras);

  for (const n of chain) graph.remove(n);
  const inIdx = (t) => (stack.inputs || []).findIndex(i => i.type === t);
  const outIdx = (t) => (stack.outputs || []).findIndex(o => o.type === t);
  for (const iw of inWires) { const i = inIdx(iw.type); if (i >= 0) iw.src.connect(iw.srcSlot, stack, i); }
  for (const ow of outWires) { const i = outIdx(ow.type); if (i >= 0) stack.connect(i, ow.target, ow.targetSlot); }
  graph.setDirtyCanvas(true, true);
  toast(`已收回 ${loras.length} 个 LoRA 为 CFT 堆栈`, "原输入与输出连线已重接到新节点");
}

function setupNode(node) {
  injectStyle();
  const old = node.widgets?.find(w => w.name === "loras_json");
  if (old) node.widgets.splice(node.widgets.indexOf(old), 1);

  const el = document.createElement("div");
  el.className = "cft-ls";
  // 新前端把 DOM widget 的 value 定义成走 options.getValue/setValue 的代理（非配置属性）：
  // 不传这两个钩子时写入会被静默丢弃。internal 是唯一事实源，w.value 是它的代理。
  let internal = parseList(old?.value || "[]");
  const w = node.addDOMWidget("loras_json", "cft_loras", el, {
    getValue: () => JSON.stringify(internal),
    setValue: (v) => {
      internal = typeof v === "string" ? parseList(v) : (Array.isArray(v) ? v : []);
      render();
    },
  });
  w.computeSize = () => [0, el.scrollHeight + 6];

  function getList() { return internal; }
  function setList(list) {
    w.value = JSON.stringify(list);   // 经 setValue 回流 → internal 更新 + render
    app.graph.setDirtyCanvas(true, true);
  }

  function render() {
    const list = internal;
    // 注意：onNodeCreated 时 element 可能还没挂进 document（detached 树也要先渲染好，
    // litegraph 首次绘制会把 wrapper 连进 DOM），不能拿 isConnected 当渲染前提
    const rows = list.map((e, i) => {
      const nm = e?.name || "";
      const sm = typeof e?.sm === "number" ? e.sm : 1;
      const off = e?.on === false;
      const tip = e?.words?.length ? ` | 🎯 ${e.words.join(", ")}` : "";
      const zh = NAME_LABELS.get(String(nm).replace(/\\/g, "/")) || "";
      const safeNm = esc(zh || nm);
      const safeTip = esc(tip);
      const nameTip = esc(zh && zh !== nm ? nm + "（原名，工作流里保存的就是它）" : nm);
      return `<div class="cft-ls-chip${off ? " off" : ""}" data-i="${i}" draggable="true" tabindex="0"
        role="listitem" aria-label="第 ${i + 1} 个：${safeNm}${off ? "（已停用）" : ""}">
        <span class="ord" title="应用顺序（拖拽，或 Alt+↑/↓ 调整）">${i + 1}</span>
        <span class="nm" data-i="${i}" title="${nameTip}（点重新打开选择器）${safeTip}">${safeNm}</span>
        <input class="st" type="number" step="0.05" min="-10" max="10" value="${sm}" data-i="${i}" title="强度（模型与 CLIP 同值）">
        <button class="tgl" data-i="${i}" title="${off ? "已停用（保留在列表，执行时跳过）——点启用" : "点停用（保留在列表）"}">${off ? "▶" : "⏸"}</button>
        <button class="del" data-i="${i}" title="移除">✕</button></div>`;
    }).join("");
    el.innerHTML = `<div class="cft-ls-list">${rows ||
      '<div class="cft-ls-empty">尚未选择 LoRA —— 点下方按钮打开选择器（多选）</div>'}</div>
      <div class="cft-ls-foot">
        <button class="pick">🔍 从库中选择</button>
        <button class="chain">→ 展开为标准链</button></div>`;
    el.querySelectorAll(".del").forEach(b => b.addEventListener("click", () => {
      const l = getList(); l.splice(+b.dataset.i, 1); setList(l);
    }));
    el.querySelectorAll(".tgl").forEach(b => b.addEventListener("click", () => {
      const l = getList(); const e = l[+b.dataset.i];
      if (e) e.on = e.on === false;   // false→true；undefined/on→false
      setList(l);
    }));
    el.querySelectorAll("input.st").forEach(inp => inp.addEventListener("change", () => {
      const l = getList(); const e = l[+inp.dataset.i];
      if (e) { const v = parseFloat(inp.value) || 0; e.sm = v; e.sc = v; }
      internal = JSON.parse(JSON.stringify(l));
      app.graph.setDirtyCanvas(true, true);
    }));
    el.querySelectorAll(".nm").forEach(s => {
      s.addEventListener("click", open);
      s.addEventListener("mouseenter", () => {
        const e = getList()[+s.dataset.i];
        if (e?.name) showHoverCard(s, e.name).catch(() => {});
      });
      s.addEventListener("mouseleave", hideHoverCard);
    });
    // 拖拽排序 + 键盘重排：列表顺序就是应用顺序（执行时按顺序依次套 LoRA）
    let dragFrom = -1;
    const chipEls = () => Array.from(el.querySelectorAll(".cft-ls-chip"));
    const focusChip = (idx) => {
      const all = chipEls();
      if (!all.length) return;
      all[Math.max(0, Math.min(all.length - 1, idx))]?.focus();
    };
    chipEls().forEach(chip => {
      chip.addEventListener("dragstart", (ev) => {
        dragFrom = +chip.dataset.i;
        chip.classList.add("dragging");
        try { ev.dataTransfer.setData("text/plain", String(dragFrom)); ev.dataTransfer.effectAllowed = "move"; } catch { }
      });
      chip.addEventListener("dragend", () => {
        dragFrom = -1;
        chipEls().forEach(c => c.classList.remove("dragging", "drop-before", "drop-after"));
      });
      chip.addEventListener("dragover", (ev) => {
        if (dragFrom < 0 || +chip.dataset.i === dragFrom) return;
        ev.preventDefault();
        const r = chip.getBoundingClientRect();
        const after = ev.clientY > r.top + r.height / 2;
        chipEls().forEach(c => c.classList.remove("drop-before", "drop-after"));
        chip.classList.add(after ? "drop-after" : "drop-before");
      });
      chip.addEventListener("drop", (ev) => {
        ev.preventDefault();
        if (dragFrom < 0) return;
        const r = chip.getBoundingClientRect();
        const after = ev.clientY > r.top + r.height / 2;
        let to = +chip.dataset.i + (after ? 1 : 0);
        if (to > dragFrom) to -= 1;   // 目标在下方时，移除源项会让下标前移一位
        const from = dragFrom;
        dragFrom = -1;
        setList(moveEntry(getList(), from, to));
        focusChip(to);
      });
      chip.addEventListener("keydown", (ev) => {
        const i = +chip.dataset.i;
        const list = getList();
        if (ev.key === "ArrowUp" && ev.altKey) { ev.preventDefault(); setList(moveEntry(list, i, i - 1)); focusChip(i - 1); }
        else if (ev.key === "ArrowDown" && ev.altKey) { ev.preventDefault(); setList(moveEntry(list, i, i + 1)); focusChip(i + 1); }
        else if (ev.key === "ArrowUp") { ev.preventDefault(); focusChip(i - 1); }
        else if (ev.key === "ArrowDown") { ev.preventDefault(); focusChip(i + 1); }
        else if (ev.key === "Enter") { ev.preventDefault(); open(); }
        else if (ev.key === " " || ev.key === "Spacebar") {
          ev.preventDefault();
          const e = list[i];
          if (e) e.on = e.on === false;
          setList(list);
          focusChip(i);
        } else if (ev.key === "Delete" || ev.key === "Backspace") {
          ev.preventDefault();
          const next = list.slice();
          next.splice(i, 1);
          setList(next);
          focusChip(Math.min(i, next.length - 1));
        }
      });
    });
    el.querySelector(".pick").addEventListener("click", open);
    el.querySelector(".chain").addEventListener("click", () => expandChain(node, getList()));
    w.render = render;
    w.computeSize = () => [0, el.scrollHeight + 6];
    node.onResize?.(node.size);
  }

  function open() {
    openPicker({
      current: getList(),
      onApply: (list) => setList(list),
      onExpand: (list) => expandChain(node, list),
      baseHint: findModelFile(node),
    }).catch(e => console.error("[cft-lora-picker]", e));
  }

  node.__cftRender = render;
  render();
  refreshNameLabels();
}

// ===== 导入别人的工作流：原生 LoraLoader 的引用名修复 =====
// 别人的工作流里 lora_name 是英文原名；本地文件可能已翻译成中文。ComfyUI 原生节点
// 不认对照名，会直接报「Value not in list」。这里提供一个显式动作（画布右键），
// 只在「当前值不在本地列表」时按对照名唯一命中改写，并在 toast 里列出每一处改动。
async function repairLoraRefs() {
  const d = await ensurePickerData();
  const items = d?.items || [];
  if (!items.length) { toast("无法修复", "LoRA 库为空或 /cft/loras 不可用"); return; }
  const res = analyzeLoraRefs(app.graph?._nodes || [], items);
  const map = new Map(res.fixable.map(x => [x.ref, x.to]));
  const fixed = [];
  for (const node of app.graph?._nodes || []) {
    const w = (node?.widgets || []).find(x => x.name === "lora_name");
    if (!w) continue;
    const cur = String(w.value ?? "");
    const to = map.get(cur);
    if (!to) continue;
    w.value = to;
    fixed.push(cur + " → " + to);
  }
  if (fixed.length) {
    app.graph.setDirtyCanvas(true, true);
    toast(`已按对照名修复 ${fixed.length} 个 LoRA 引用（未保存，确认后自行保存工作流）`,
      fixed.slice(0, 4).join("；") + (fixed.length > 4 ? " …" : ""));
    scheduleWorkflowCheck(300);
  } else if (res.ambiguous.length) {
    toast("有引用对应多个本地文件，未改动", res.ambiguous.slice(0, 4).map(x => x.ref).join("；"));
  } else if (res.missing.length) {
    toast("没有可对照的本地文件", "仍缺失：" + res.missing.slice(0, 4).join("；"));
  } else {
    toast("没有需要修复的 LoRA 引用", "所有 lora_name 都能在本地找到");
  }
}

// ===== 工作流体检横幅（v0.7.0）=====
// 加载工作流后自动体检 lora_name：能按对照名修的、命中多个文件的、本地确实没有的分开报；
// 「按对照名修复」复用上面的显式修复，不静默改节点。横幅按「当前名单」去重，改名后才重报。
let wfBanner = null;
let wfSig = "";
let wfDismissed = "";
let wfTimer = 0;

function hideWorkflowBanner() {
  if (wfBanner) { wfBanner.remove(); wfBanner = null; }
}

function showWorkflowBanner(res) {
  const sig = JSON.stringify([res.fixable.map(x => x.ref), res.ambiguous.map(x => x.ref), res.missing]);
  if (!res.fixable.length && !res.ambiguous.length && !res.missing.length) {
    wfSig = "";
    hideWorkflowBanner();
    return;
  }
  if (sig === wfSig && wfBanner) return;
  wfSig = sig;
  if (sig === wfDismissed) { hideWorkflowBanner(); return; }
  hideWorkflowBanner();
  const parts = [];
  if (res.fixable.length) parts.push(`${res.fixable.length} 个可按对照名修复`);
  if (res.ambiguous.length) parts.push(`${res.ambiguous.length} 个对应多个本地文件`);
  if (res.missing.length) parts.push(`${res.missing.length} 个本地缺失`);
  const box = document.createElement("div");
  box.className = "cft-wf-banner";
  box.innerHTML = `<span class="dot"></span>
    <span class="txt">CFT：<b>${parts.join(" · ")}</b>（LoRA 引用）</span>
    ${res.fixable.length ? '<button class="fix">按对照名修复</button>' : ""}
    <button class="copy">复制名单</button>
    <button class="x" title="本次先不看（工作流再变会重新提示）">✕</button>`;
  document.body.appendChild(box);
  wfBanner = box;
  const fix = box.querySelector(".fix");
  if (fix) fix.addEventListener("click", () => { repairLoraRefs().catch(e => console.error("[cft-lora-picker]", e)); });
  box.querySelector(".copy").addEventListener("click", () => {
    const lines = []
      .concat(res.fixable.map(x => `${x.ref} → ${x.to}`))
      .concat(res.ambiguous.map(x => `${x.ref} → ${x.hits.join(" / ")}`))
      .concat(res.missing);
    navigator.clipboard?.writeText(lines.join("\n"))
      .then(() => toast("已复制 LoRA 引用名单", `${lines.length} 行`, "success"))
      .catch(() => toast("复制失败", "浏览器剪贴板不可用", "warn"));
  });
  box.querySelector(".x").addEventListener("click", () => { wfDismissed = sig; hideWorkflowBanner(); });
}

async function checkWorkflowRefs() {
  try {
    const nodes = app.graph?._nodes || [];
    if (!nodes.some(n => (n?.widgets || []).some(w => w?.name === "lora_name"))) {
      hideWorkflowBanner();
      return;
    }
    const d = await ensurePickerData();
    const items = d?.items || [];
    if (!items.length) return;
    showWorkflowBanner(analyzeLoraRefs(nodes, items));
  } catch (e) {
    console.error("[cft-lora-picker] 工作流体检失败", e);
  }
}

function scheduleWorkflowCheck(delay = 600) {
  clearTimeout(wfTimer);
  wfTimer = setTimeout(checkWorkflowRefs, delay);
}

app.registerExtension({
  name: "CFT.LoraStack",
  async setup() {
    try {
      if (typeof app.loadGraphData === "function" && !app.__cftGraphHooked) {
        app.__cftGraphHooked = true;
        const orig = app.loadGraphData.bind(app);
        app.loadGraphData = async function (...args) {
          const r = await orig(...args);
          scheduleWorkflowCheck(900);
          return r;
        };
      }
    } catch (e) { console.error("[cft-lora-picker] 工作流加载钩子安装失败", e); }
    scheduleWorkflowCheck(1200);
    setInterval(() => {
      if (document.visibilityState === "visible") scheduleWorkflowCheck(0);
    }, 15000);
  },
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name === "LoraLoader") {
      // 展开为标准链的回退入口：只对带 cft_expanded 标记的节点追加菜单项
      // （标记由 expandChain 写入，随工作流序列化保存，重载后仍可收回）
      const origMenu = nodeType.prototype.getExtraMenuOptions;
      nodeType.prototype.getExtraMenuOptions = function (_, options) {
        const r = origMenu?.apply(this, arguments);
        try {
          if (this.properties?.cft_expanded) {
            options.push({
              content: "↩ 收回为 CFT LoRA 堆栈",
              callback: () => {
                try { collapseToStack(this); }
                catch (e) {
                  console.error("[cft-lora-picker] 收回失败", e);
                  toast("收回失败", String(e?.message || e));
                }
              },
            });
          }
        } catch (e) { console.error("[cft-lora-picker] 构造收回菜单失败", e); }
        return r;
      };
      return;
    }
    if (nodeData.name !== "CftLoraStack") return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      try { setupNode(this); }
      catch (e) { console.error("[cft-lora-picker] 节点 UI 初始化失败", e); }
      return r;
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const r = onConfigure?.apply(this, arguments);
      // 工作流加载时 litegraph 直接给 widget.value 赋值，不触发任何渲染钩子，补一次
      try { this.widgets?.find(w => w.name === "loras_json")?.render?.(); }
      catch (e) { console.error("[cft-lora-picker] 恢复渲染失败", e); }
      return r;
    };
  },
  getCanvasMenuOptions() {
    return [null, {
      content: "CFT：按旧名 / 译名修复 LoRA 引用",
      callback: () => { repairLoraRefs().catch(e => console.error("[cft-lora-picker]", e)); },
    }];
  },
});
