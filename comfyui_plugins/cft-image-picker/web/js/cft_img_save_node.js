// CftSaveToReference 节点前端：collection/save/filename_prefix 用原生 widget，
// 只加一个 DOM widget 显示「上次保存结果」小字（成功/已存在/失败原因）。
// 结果来自节点执行的 {"ui": {"text": [JSON]}}（nodes.py save_and_pass 返回），
// 并同步存 node.properties.cft_save_status——工作流重载后小字还在。
// 注意：文件在 web/js/ 子目录时 app 必须三级向上（../../../scripts/app.js）。
import { app } from "../../../scripts/app.js";

const CSS = `
.cft-sv { font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif;
  font-size: 10.5px; line-height: 1.45; opacity: .8; padding: 1px 2px; }
.cft-sv .hd { opacity: .55; margin-bottom: 2px; }
.cft-sv .row { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cft-sv .ok { color: #7fd17f; }
.cft-sv .dup { color: #e0b452; }
.cft-sv .err { color: #e05252; }
`;

let styleInjected = false;
function injectStyle() {
  if (styleInjected) return;
  const st = document.createElement("style");
  st.textContent = CSS;
  document.head.appendChild(st);
  styleInjected = true;
}

function escLike(s) {
  return String(s ?? "").replace(/[&<>"]/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"
  }[c]));
}

function parsePayload(data) {
  try {
    const raw = data?.ui?.text?.[0];
    const v = JSON.parse(typeof raw === "string" ? raw : "null");
    return (v && typeof v === "object" && Array.isArray(v.results)) ? v : null;
  } catch { return null; }
}

function rowHtml(r) {
  const name = String(r.path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();
  if (r.ok && r.already) return `<div class="row dup" title="${escLike(r.path)}">↺ 已存在（跳过）${escLike(name)}</div>`;
  if (r.ok) return `<div class="row ok" title="${escLike(r.savedPath || r.path)}">✓ 已入库${r.collection ? "「" + escLike(r.collection) + "」" : ""} ${escLike(name)}</div>`;
  const why = r.reason === "desktop_offline" ? "桌面端未运行"
    : r.reason === "bad_local_path" ? "本地文件不存在"
    : r.reason || r.msg || "失败";
  return `<div class="row err" title="${escLike(r.msg || r.reason || "")}">✗ 未入库（${escLike(why)}）${escLike(name)}</div>`;
}

function setupNode(node) {
  injectStyle();
  const el = document.createElement("div");
  el.className = "cft-sv";
  const w = node.addDOMWidget("save_status", "cft_save_status", el, {
    getValue: () => "",
    setValue: () => { /* 状态只经 properties 持久化，不走 widget 序列化 */ },
  });
  w.computeSize = () => [0, el.scrollHeight + 4];

  const show = (payload) => {
    const results = payload?.results || [];
    el.innerHTML = results.length
      ? `<div class="hd">上次保存${payload.collection ? " → " + escLike(payload.collection) : ""}</div>` +
        results.slice(0, 8).map(rowHtml).join("") +
        (results.length > 8 ? `<div class="hd">…共 ${results.length} 张</div>` : "")
      : "";
    node.onResize?.(node.size);
    w.computeSize = () => [0, el.scrollHeight + 4];
  };

  node._cftSaveShow = (payload) => {
    if (payload) {
      node.properties = node.properties || {};
      node.properties.cft_save_status = payload;
      show(payload);
    }
  };
  if (node.properties?.cft_save_status) show(node.properties.cft_save_status);
}

app.registerExtension({
  name: "CFT.SaveToReference",
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "CftSaveToReference") return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      try { setupNode(this); }
      catch (e) { console.error("[cft-image-picker] 入库节点 UI 初始化失败", e); }
      return r;
    };
    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (data) {
      const r = onExecuted?.apply(this, arguments);
      try { this._cftSaveShow?.(parsePayload(data)); }
      catch (e) { console.error("[cft-image-picker] 保存状态渲染失败", e); }
      return r;
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const r = onConfigure?.apply(this, arguments);
      // 工作流加载：litegraph 直接赋 properties，补一次状态小字渲染
      try {
        const st = this.properties?.cft_save_status;
        if (st) this._cftSaveShow?.(st);
      } catch (e) { console.error("[cft-image-picker] 恢复保存状态失败", e); }
      return r;
    };
  },
});
