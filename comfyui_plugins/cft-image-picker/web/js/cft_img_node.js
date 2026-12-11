// CftLoadImage 节点前端：把 img_ref 字符串 widget 换成 DOM widget，
// 显示当前图缩略（读失败显示占位）+「🖼 从库中选择」「✕ 清除」。
// 应用选择前调 /cftimg/resolve 校验（拿最新绝对路径 + 存在性），通过才写 img_ref JSON。
// 序列化仍然走 img_ref（字符串），后端 nodes.py 是唯一事实消费者。
// 注意：文件在 web/js/ 子目录时 app 必须三级向上（../../../scripts/app.js）。
import { app } from "../../../scripts/app.js";
import { openImgPicker } from "./cft_img_picker.js";

const CSS = `
.cft-ip { display: flex; flex-direction: column; gap: 5px; padding: 2px 4px;
  font-family: system-ui, "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 11.5px; }
.cft-ip-view { position: relative; border: 1px solid rgba(128,128,128,.35); border-radius: 7px;
  overflow: hidden; background: rgba(0,0,0,.25); min-height: 60px;
  display: flex; align-items: center; justify-content: center; }
.cft-ip-view img { width: 100%; max-height: 220px; object-fit: contain; display: block; }
.cft-ip-view .ph { padding: 14px 8px; opacity: .5; font-size: 11px; text-align: center; }
.cft-ip-lb { font-size: 11px; opacity: .75; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cft-ip-foot { display: flex; gap: 6px; }
.cft-ip-foot button { flex: 1; padding: 5px 4px; font-size: 11px; border-radius: 5px; cursor: pointer;
  border: 1px solid rgba(128,128,128,.4); background: rgba(128,128,128,.12); color: inherit; }
.cft-ip-foot button:hover { border-color: #e05252; color: #e05252; }
`;

let styleInjected = false;
function injectStyle() {
  if (styleInjected) return;
  const st = document.createElement("style");
  st.textContent = CSS;
  document.head.appendChild(st);
  styleInjected = true;
}

function toast(summary, detail, severity) {
  try {
    app.extensionManager.toast.add({ severity: severity || "info", summary, detail: detail || "", life: 5000 });
  } catch { console.log("[cft-image-picker]", summary, detail || ""); }
}

function parseRef(s) {
  try {
    const v = JSON.parse(typeof s === "string" ? (s || "{}") : "{}");
    return (v && typeof v === "object" && !Array.isArray(v)) ? v : {};
  } catch { return {}; }
}

function previewUrl(ref) {
  if (!ref || !ref.src || ref.id == null) return "";
  if (ref.src === "input") return "/cftimg/preview?src=input&id=" + encodeURIComponent(String(ref.id));
  if (ref.src === "media") return "/cftimg/preview?src=media&id=" + encodeURIComponent(String(ref.id)) + "&w=440";
  return "/cftimg/preview?src=reference&id=" + encodeURIComponent(String(ref.id)) + "&w=440";
}

function setupNode(node) {
  injectStyle();
  const old = node.widgets?.find(w => w.name === "img_ref");
  if (old) node.widgets.splice(node.widgets.indexOf(old), 1);

  const el = document.createElement("div");
  el.className = "cft-ip";
  // 新前端把 DOM widget 的 value 定义成走 options.getValue/setValue 的代理（非配置属性）：
  // 不传这两个钩子时写入会被静默丢弃。internal 是唯一事实源，w.value 是它的代理。
  let internal = parseRef(old?.value);
  const w = node.addDOMWidget("img_ref", "cft_image", el, {
    getValue: () => JSON.stringify(internal),
    setValue: (v) => {
      internal = parseRef(typeof v === "string" ? v : JSON.stringify(v ?? {}));
      render();
    },
  });
  w.computeSize = () => [0, el.scrollHeight + 6];

  function write(next) {
    internal = next;
    w.value = JSON.stringify(internal);   // 经 setValue 回流 → internal 更新 + render
    app.graph.setDirtyCanvas(true, true);
  }

  function render() {
    const has = internal && internal.path;
    const url = previewUrl(internal);
    el.innerHTML = `
      <div class="cft-ip-view">${url
        ? `<img loading="lazy" src="${url}" alt="" onerror="this.outerHTML='<div class=&quot;ph&quot;>图片读取失败<br>（文件可能已移动/删除）</div>'">`
        : `<div class="ph">${has ? "路径缺失，请重新选择" : "尚未选择图片"}</div>`}
      </div>
      <div class="cft-ip-lb" title="${has ? String(internal.label || internal.path).replace(/"/g, "&quot;") : ""}">
        ${has ? escLike(internal.label || internal.path) : "—"}
        ${internal.src === "input" ? "（input）" : internal.src === "reference" ? "（参考图库）" : internal.src === "media" ? "（媒体库）" : ""}</div>
      <div class="cft-ip-foot">
        <button class="pick">🖼 从库中选择</button>
        <button class="clear" ${has ? "" : "disabled"} style="flex:0 0 56px">✕ 清除</button></div>`;
    el.querySelector(".pick").addEventListener("click", open);
    el.querySelector(".clear").addEventListener("click", () => write({}));
    node.onResize?.(node.size);
    w.computeSize = () => [0, el.scrollHeight + 6];
  }

  function escLike(s) {
    return String(s ?? "").replace(/[&<>"]/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"
    }[c]));
  }

  // 应用选择：先 /cftimg/resolve 校验（拿最新绝对路径 + 存在性），通过才写 img_ref
  async function apply(sel) {
    let resp;
    try {
      resp = await fetch("/cftimg/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ src: sel.src, id: sel.id, path: sel.path }),
      }).then(r => r.json());
    } catch (e) {
      toast("校验失败，未应用", String(e), "error");
      return;
    }
    if (!resp?.ok) { toast("校验失败，未应用", resp?.msg || "resolve 不可用", "error"); return; }
    if (!resp.exists) {
      toast("文件不存在，未应用",
        (resp.reason === "not_in_library" ? (sel.src === "media" ? "该文件已不在媒体库（可能被移动/删除）。" : "该图已从参考图库删除。") : "")
        + (resp.path ? `路径：${resp.path}` : "路径未知"), "error");
      return;
    }
    write({ src: sel.src, id: sel.id, path: resp.path, label: sel.label });
    toast("已应用" + (resp.moved ? "（检测到文件已移动，已更新路径）" : ""),
      `${sel.label} → 节点 #${node.id}`);
  }

  // 校验选择：拿最新绝对路径 + 存在性；失败返回原因，不写节点
  async function resolveSel(sel) {
    let resp;
    try {
      resp = await fetch("/cftimg/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ src: sel.src, id: sel.id, path: sel.path }),
      }).then(r => r.json());
    } catch (e) {
      return { ok: false, msg: String(e) };
    }
    if (!resp?.ok) return { ok: false, msg: resp?.msg || "resolve 不可用" };
    if (!resp.exists) {
      return { ok: false, msg: (resp.reason === "not_in_library"
        ? (sel.src === "media" ? "该文件已不在媒体库（可能被移动/删除）。" : "该图已从参考图库删除。") : "")
        + (resp.path ? `路径：${resp.path}` : "路径未知") };
    }
    return { ok: true, moved: !!resp.moved,
             ref: { src: sel.src, id: sel.id, path: resp.path, label: sel.label } };
  }

  // 批量插入：每张图一个 CftLoadImage 节点，摆在本节点右侧；单张失败不影响其它张
  async function applyMany(list) {
    const done = [], failed = [];
    for (const sel of list || []) {
      const r = await resolveSel(sel);
      if (r.ok) done.push(r.ref);
      else failed.push(`${sel.label || sel.id}：${r.msg}`);
    }
    if (!done.length) {
      toast("没有可插入的图片", failed.slice(0, 3).join("；") || "全部校验失败", "error");
      return;
    }
    const LG = globalThis.LiteGraph;
    if (!LG || typeof LG.createNode !== "function") {
      toast("无法创建节点", "LiteGraph 不可用（前端版本不支持）", "error");
      return;
    }
    let created = 0;
    done.forEach((ref, i) => {
      const n = LG.createNode("CftLoadImage");
      if (!n) return;
      n.pos = [node.pos[0] + 340 + (i % 3) * 320, node.pos[1] - 80 + Math.floor(i / 3) * 250];
      app.graph.add(n);
      const w = (n.widgets || []).find(x => x.name === "img_ref");
      if (w) w.value = JSON.stringify(ref);
      created++;
    });
    if (!created) { toast("没有插入任何节点", "CftLoadImage 节点类型不可用", "error"); return; }
    app.graph.setDirtyCanvas(true, true);
    toast(`已插入 ${created} 个图像选择节点`,
      failed.length ? `${failed.length} 张未插入：${failed.slice(0, 2).join("；")}` : (done[0].label || ""));
  }

  function open() {
    openImgPicker({
      current: internal && internal.path ? internal : null,
      onApply: (sel) => apply(sel),
      onApplyMany: (list) => applyMany(list),
    }).catch(e => console.error("[cft-image-picker]", e));
  }

  w.render = render;   // onConfigure（工作流加载）后补渲染用
  render();
}

app.registerExtension({
  name: "CFT.ImagePicker",
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "CftLoadImage") return;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onNodeCreated?.apply(this, arguments);
      try { setupNode(this); }
      catch (e) { console.error("[cft-image-picker] 节点 UI 初始化失败", e); }
      return r;
    };
    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function () {
      const r = onConfigure?.apply(this, arguments);
      // 工作流加载时 litegraph 直接给 widget.value 赋值，不触发任何渲染钩子，补一次
      try { this.widgets?.find(w => w.name === "img_ref")?.render?.(); }
      catch (e) { console.error("[cft-image-picker] 恢复渲染失败", e); }
      return r;
    };
  },
});
