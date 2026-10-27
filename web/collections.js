/* 手动合集：资源库里的静态挑选；只写索引，不复制/移动/删除文件。 */
(function () {
  "use strict";

  const escText = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const list = (v) => Array.isArray(v) ? v : [];
  const num = (v) => Number(v || 0) || 0;
  const clock = (ts) => {
    const n = num(ts);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "—"; }
  };

  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function libState() {
    if (typeof window.cftCollectionsState === "function") {
      try { return window.cftCollectionsState() || {}; } catch (_) { return {}; }
    }
    return {};
  }

  async function confirmText(text, okLabel) {
    if (typeof window.confirmBox !== "function") return false;
    try { return !!(await window.confirmBox(text, okLabel)); } catch (_) { return false; }
  }

  function rowsHtml(st) {
    const state = libState();
    const selected = list(state.selected);
    const activeIds = list(state.activeIds).map(Number);
    const items = list((st.data || {}).items);
    if (!items.length) {
      return '<div class="appst-note">还没有手动合集。先在上面输入名称新建一个，' +
        "或在多选后把已选条目加入合集。</div>";
    }
    return '<div class="cl-list">' + items.map((item) => {
      const id = num(item.id);
      const active = activeIds.includes(id);
      const disabled = selected.length ? "" : " disabled";
      return '<article class="cl-item' + (active ? " active" : "") + '">' +
        '<div class="cl-head"><span class="cl-name">' + escText(item.name || "未命名合集") +
          '</span><span class="appst-dim">' + num(item.count) + " 项" +
          (active ? " · 正在筛选" : "") + "</span></div>" +
        '<div class="cl-meta">更新于 ' + escText(clock(item.updated_at)) + "</div>" +
        '<div class="cl-actions">' +
          '<button class="btn" type="button" data-cl-act="apply" data-id="' + id + '">查看</button>' +
          '<button class="btn" type="button" data-cl-act="add" data-id="' + id + '"' + disabled +
            ' title="' + (selected.length ? "把已选的 " + selected.length + " 项加入这个合集" : "先在资源库多选条目") +
            '">加入已选' + (selected.length ? "（" + selected.length + "）" : "") + "</button>" +
          '<button class="btn" type="button" data-cl-act="remove" data-id="' + id + '"' + disabled +
            ">移出已选</button>" +
          '<button class="btn" type="button" data-cl-act="edit" data-id="' + id + '">重命名</button>' +
          '<button class="btn btn-danger" type="button" data-cl-act="delete" data-id="' + id + '">删除</button>' +
        "</div></article>";
    }).join("") + "</div>";
  }

  function render() {
    const st = current;
    if (!st) return;
    const state = libState();
    const activeIds = list(state.activeIds);
    const items = list((st.data || {}).items);
    const activeName = st.editing && st.editing.name ? st.editing.name : "";
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>手动合集</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">手动挑选的静态合集，与智能相册（动态筛选）互补。' +
        "只写资源库索引：不复制、不移动、不删除任何媒体文件。</p>" +
      '<div class="appst-body">' +
        '<div class="appst-summary">' +
          '<span class="appst-stat">合集 <b>' + items.length + "</b></span>" +
          '<span class="appst-stat">已选条目 <b>' + list(state.selected).length + "</b></span>" +
          (activeIds.length ? '<span class="appst-stat ok">正在筛选合集 <b>#' +
            escText(activeIds.join(" / #")) + "</b></span>" : "") +
        "</div>" +
        '<div class="cl-create">' +
          '<input class="input" id="clName" maxlength="40" placeholder="合集名称（1–40 字符）" value="' +
            escText(st.editing ? st.editing.name : "") + '"/>' +
          '<button class="btn btn-primary" type="button" id="clSave">' +
            (st.editing ? "保存重命名" : "新建合集") + "</button>" +
          (st.editing ? '<button class="btn" type="button" id="clCancelEdit">取消重命名</button>' : "") +
        "</div>" +
        (st.error ? '<div class="appst-error">' + escText(st.error) + "</div>" : "") +
        (st.data ? rowsHtml(st) : '<div class="appst-note">正在读取合集…</div>') +
        (list((st.data || {}).warnings).length ? '<div class="appst-warn">' +
          list(st.data.warnings).map(escText).join("<br/>") + "</div>" : "") +
      "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      '<div class="rd-actions"><button class="btn" type="button" data-cl-act="refresh"' +
        (st.busy ? " disabled" : "") + ">刷新</button>" +
        '<button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function findItem(st, id) {
    return list((st.data || {}).items).find((item) => num(item.id) === num(id)) || null;
  }

  function bind() {
    const st = current;
    if (!st) return;
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
    const save = st.dlg.querySelector("#clSave");
    if (save) save.addEventListener("click", () => saveCollection(st));
    const cancelEdit = st.dlg.querySelector("#clCancelEdit");
    if (cancelEdit) cancelEdit.addEventListener("click", () => { st.editing = null; st.message = ""; render(); });
    st.dlg.querySelectorAll("[data-cl-act]").forEach((el) => {
      el.addEventListener("click", () => {
        const act = el.dataset.clAct;
        if (act === "refresh") { load(st); return; }
        const item = findItem(st, el.dataset.id);
        if (!item) return;
        if (act === "apply") { applyCollection(st, item); return; }
        if (act === "add") { addSelected(st, item); return; }
        if (act === "remove") { removeSelected(st, item); return; }
        if (act === "edit") {
          st.editing = { id: num(item.id), name: String(item.name || "") };
          st.message = "";
          render();
          const input = st.dlg.querySelector("#clName");
          if (input) { input.focus(); input.select(); }
          return;
        }
        if (act === "delete") deleteCollection(st, item);
      });
    });
  }

  function applyCollection(st, item) {
    close();
    if (typeof window.libApplyCollection === "function") {
      window.libApplyCollection([num(item.id)], String(item.name || ""));
    }
  }

  async function saveCollection(st) {
    const input = st.dlg.querySelector("#clName");
    const name = String((input || {}).value || "").trim();
    if (!name) { st.message = "合集名称不能为空"; render(); return; }
    const editing = st.editing ? num(st.editing.id) : 0;
    if (!(await confirmText((editing ? "重命名合集为「" + name + "」？" : "新建合集「" + name + "」？") +
        "\n只写资源库索引，不复制、不移动、不删除任何媒体文件。"))) return;
    let raw = null;
    try { raw = asJson(await api.call("lib_collection_save", name, editing)); } catch (_) { raw = null; }
    if (!raw || !raw.ok) { st.message = (raw && raw.msg) || "保存合集失败"; render(); return; }
    st.editing = null;
    st.message = raw.msg || "合集已保存";
    await load(st);
    if (editing && list(libState().activeIds).map(Number).includes(editing)) {
      // 正在筛选这个合集：同步新名字
      if (typeof window.libApplyCollection === "function") {
        window.libApplyCollection([editing], name);
      }
    }
  }

  async function addSelected(st, item) {
    const selected = list(libState().selected);
    if (!selected.length) { st.message = "先在资源库多选条目，再回来加入合集"; render(); return; }
    let preview = null;
    try { preview = asJson(await api.call("lib_collection_add", num(item.id), JSON.stringify(selected), false)); }
    catch (_) { preview = null; }
    if (!preview || !preview.ok) { st.message = (preview && preview.msg) || "预览失败"; render(); return; }
    if (!(await confirmText(preview.msg || ("把已选的 " + selected.length + " 项加入合集？")))) return;
    let res = null;
    try { res = asJson(await api.call("lib_collection_add", num(item.id), JSON.stringify(selected), true)); }
    catch (_) { res = null; }
    if (!res || !res.ok) { st.message = (res && res.msg) || "加入合集失败"; render(); return; }
    st.message = res.msg || "已加入合集";
    await load(st);
  }

  async function removeSelected(st, item) {
    const selected = list(libState().selected);
    if (!selected.length) { st.message = "先在资源库多选条目"; render(); return; }
    let preview = null;
    try { preview = asJson(await api.call("lib_collection_remove", num(item.id), JSON.stringify(selected), false)); }
    catch (_) { preview = null; }
    if (!preview || !preview.ok) { st.message = (preview && preview.msg) || "预览失败"; render(); return; }
    if (!(await confirmText(preview.msg || "从合集移出已选条目？不删除媒体文件。"))) return;
    let res = null;
    try { res = asJson(await api.call("lib_collection_remove", num(item.id), JSON.stringify(selected), true)); }
    catch (_) { res = null; }
    if (!res || !res.ok) { st.message = (res && res.msg) || "移出合集失败"; render(); return; }
    st.message = res.msg || "已移出合集";
    await load(st);
  }

  async function deleteCollection(st, item) {
    let preview = null;
    try { preview = asJson(await api.call("lib_collection_delete", num(item.id), false)); }
    catch (_) { preview = null; }
    if (!preview || !preview.ok) { st.message = (preview && preview.msg) || "预览失败"; render(); return; }
    if (!(await confirmText(preview.msg || ("删除合集「" + item.name + "」？只删配置，不删除媒体文件。")))) return;
    let res = null;
    try { res = asJson(await api.call("lib_collection_delete", num(item.id), true)); }
    catch (_) { res = null; }
    if (!res || !res.ok) { st.message = (res && res.msg) || "删除合集失败"; render(); return; }
    st.message = res.msg || "合集已删除";
    st.editing = null;
    await load(st);
  }

  async function load(st) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    render();
    try {
      const raw = asJson(await api.call("lib_collections"));
      if (current !== st) return;
      if (!raw.ok) {
        st.data = null;
        st.error = raw.msg || (list(raw.warnings)[0] || "读取合集失败");
      } else {
        st.data = raw;
      }
    } catch (e) {
      if (current !== st) return;
      st.data = null;
      st.error = "读取合集失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
    if (st.data && typeof window.libCollectionsChanged === "function") {
      try { window.libCollectionsChanged(list(st.data.items).map((item) => num(item.id))); }
      catch (_) { }
    }
  }

  function open() {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog cl-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "手动合集");
    const st = { mask, dlg, data: null, error: "", busy: false, message: "", editing: null, aiOff: null };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("collections", close,
        { group: "dialogs", kind: "info", title: "手动合集", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    load(st);
  }

  window.CftCollections = { open, close };
})();
