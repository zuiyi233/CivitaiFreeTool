/* 媒体库近重复图片：只读 dHash 分组；清理复用既有批量删除（系统回收站）并二次确认。 */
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

  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function fmtBytes(n) {
    const value = num(n);
    if (value >= 1024 * 1024 * 1024) return (value / (1024 * 1024 * 1024)).toFixed(2) + " GB";
    if (value >= 1024 * 1024) return (value / (1024 * 1024)).toFixed(1) + " MB";
    if (value >= 1024) return (value / 1024).toFixed(1) + " KB";
    return value + " B";
  }

  function fmtTime(ts) {
    const n = num(ts);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "—"; }
  }

  function selectedIds(st) {
    return Array.from(st.sel || []);
  }

  function selectedBytes(st) {
    let sum = 0;
    for (const group of list((st.data || {}).groups)) {
      for (const member of list(group.members)) {
        if (st.sel.has(String(member.id))) sum += num(member.size);
      }
    }
    return sum;
  }

  function memberHtml(st, member, withThumb) {
    const id = String(member.id);
    const keeper = !!member.is_keeper;
    const checked = keeper ? false : st.sel.has(id);
    const thumb = withThumb && st.thumbs[member.path]
      ? '<img class="md-thumb" src="' + escText(st.thumbs[member.path]) + '" alt=""/>'
      : '<span class="md-thumb md-thumb-empty" aria-hidden="true"></span>';
    const meta = [];
    if (member.width && member.height) meta.push(Number(member.width) + "×" + Number(member.height));
    meta.push(fmtBytes(member.size));
    meta.push(fmtTime(member.mtime));
    return '<div class="md-member' + (keeper ? " md-keeper" : "") + '">' +
      '<label class="md-check"><input type="checkbox" data-md-id="' + escText(id) + '" data-md-size="' +
        escText(String(num(member.size))) + '"' + (keeper ? " disabled" : "") +
        (checked ? " checked" : "") + '/></label>' + thumb +
      '<div class="md-meta"><strong title="' + escText(member.path || "") + '">' +
        escText(member.name || "未命名") + "</strong>" +
        '<span class="appst-dim">' + escText(meta.join(" · ")) + "</span>" +
        '<span class="md-path" title="' + escText(member.path || "") + '">' +
          escText(member.relpath || member.path || "") + "</span></div>" +
      (keeper ? '<span class="appst-badge ok">保留 · ' +
        escText(member.keeper_reason || "建议") + "</span>" : "") +
      "</div>";
  }

  function groupHtml(st, group, index) {
    const members = list(group.members);
    const withThumb = members.slice(0, 8);
    const rest = members.slice(8);
    const hiddenCount = Math.max(0, num(group.count) - members.length);
    return '<section class="md-group" data-md-group="' + index + '">' +
      '<div class="md-group-head"><div><strong>组 ' + (index + 1) + "</strong>" +
        '<span class="appst-dim"> ' + num(group.count) + " 张 · 可省 " +
        fmtBytes(group.wasted) + "</span>" +
        (group.identical_hash ? '<span class="appst-badge dim">指纹相同</span>' : "") +
        (group.truncated || hiddenCount ? '<span class="appst-badge warn">还有 ' +
          (hiddenCount || Math.max(0, num(group.count) - members.length)) + " 张未列出</span>" : "") +
      "</div><div class=\"md-group-actions\">" +
        '<button class="btn btn-tiny" type="button" data-md-act="pick-group" data-group="' + index + '">选中本组其余</button>' +
        '<button class="btn btn-tiny" type="button" data-md-act="clear-group" data-group="' + index + '">本组全不选</button>' +
      "</div></div>" +
      withThumb.map((member) => memberHtml(st, member, true)).join("") +
      rest.map((member) => memberHtml(st, member, false)).join("") +
      "</section>";
  }

  function summaryHtml(st) {
    if (st.error) return '<div class="appst-error">' + escText(st.error) + "</div>";
    const data = st.data;
    if (!data) return '<div class="appst-note">正在生成近重复分组…</div>';
    const totals = data.totals || {};
    return '<div class="appst-summary">' +
        '<span class="appst-stat">图片 <b>' + num(totals.images) + "</b></span>" +
        '<span class="appst-stat">已指纹 <b>' + num(totals.hashed) + "</b></span>" +
        '<span class="appst-stat">本次新算 <b>' + num(totals.computed) + "</b></span>" +
        '<span class="appst-stat">复用缓存 <b>' + num(totals.reused) + "</b></span>" +
        '<span class="appst-stat warn">未指纹 <b>' + num(totals.unhashed) + "</b></span>" +
        '<span class="appst-stat warn">分组 <b>' + num(totals.groups) + "</b></span>" +
        '<span class="appst-stat warn">可省 <b>' + fmtBytes(totals.wasted_bytes) + "</b></span>" +
      "</div>" + (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function footerHtml(st) {
    const ids = selectedIds(st);
    return '<span class="md-sel" aria-live="polite">已选 <b>' + ids.length + "</b> 张 · " +
      fmtBytes(selectedBytes(st)) + "</span>" +
      '<button class="btn btn-danger" type="button" data-md-act="recycle"' +
        (st.busy || !ids.length ? " disabled" : "") + ">移入回收站…</button>" +
      '<button class="btn" type="button" data-md-act="refresh"' + (st.busy ? " disabled" : "") +
        ">重新检测</button>";
  }

  function render() {
    const st = current;
    if (!st) return;
    const groups = list((st.data || {}).groups);
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>近重复图片</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">按 dHash 指纹（EXIF 方向纠正后缩放）把相似图片归为一组；建议保留项默认不勾，' +
        "其余默认勾选。只有点「移入回收站…」并确认后才会调用既有批量删除，取消什么都不动。</p>" +
      '<div class="md-toolbar"><label class="appst-check">相似阈值 ' +
        '<select class="input" data-md-threshold>' +
          [4, 8, 12].map((value) => '<option value="' + value + '"' +
            (Number(st.threshold) === value ? " selected" : "") + ">" + value + "</option>").join("") +
        "</select></label><span class=\"appst-dim\">阈值越大，分组越宽；0–16 为有效范围</span>" +
        "</div>" +
      '<div class="appst-body">' + summaryHtml(st) +
        (groups.length ? groups.map((group, index) => groupHtml(st, group, index)).join("")
          : '<div class="appst-note">没有可显示的近似重复分组。</div>') +
      "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      (st.result ? '<div class="appst-result">' + escText(st.result) + "</div>" : "") +
      '<div class="rd-actions md-actions">' + footerHtml(st) +
        '<button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function updateFooter() {
    const st = current;
    if (!st) return;
    const box = st.dlg.querySelector(".md-actions");
    if (box) box.innerHTML = footerHtml(st);
    bindFooter();
  }

  function bindFooter() {
    const st = current;
    if (!st) return;
    const recycle = st.dlg.querySelector('[data-md-act="recycle"]');
    if (recycle) recycle.addEventListener("click", () => recycleSelected(st));
    const refresh = st.dlg.querySelector('[data-md-act="refresh"]');
    if (refresh) refresh.addEventListener("click", () => load(st, true));
  }

  function bind() {
    const st = current;
    if (!st) return;
    st.dlg.querySelectorAll("[data-md-id]").forEach((box) => {
      box.addEventListener("change", () => {
        const id = box.dataset.mdId || "";
        if (box.checked) st.sel.add(id); else st.sel.delete(id);
        updateFooter();
      });
    });
    st.dlg.querySelectorAll(".md-group-actions [data-md-act]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.mdAct;
        if (act === "pick-group") pickGroup(st, Number(btn.dataset.group));
        else if (act === "clear-group") clearGroup(st, Number(btn.dataset.group));
      });
    });
    const threshold = st.dlg.querySelector("[data-md-threshold]");
    if (threshold) threshold.addEventListener("change", () => {
      st.threshold = Number(threshold.value) || 8;
      load(st, false);
    });
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
    bindFooter();
  }

  function pickGroup(st, index) {
    const group = list((st.data || {}).groups)[index];
    if (!group) return;
    for (const member of list(group.members)) {
      if (!member.is_keeper) st.sel.add(String(member.id));
    }
    render();
  }

  function clearGroup(st, index) {
    const group = list((st.data || {}).groups)[index];
    if (!group) return;
    for (const member of list(group.members)) st.sel.delete(String(member.id));
    render();
  }

  async function loadThumbs(st) {
    if (!st || current !== st) return;
    const paths = [];
    for (const group of list((st.data || {}).groups)) {
      for (const member of list(group.members).slice(0, 8)) {
        if (member.path && !st.thumbs[member.path] && !st.thumbTried.has(member.path)) {
          st.thumbTried.add(member.path);
          paths.push(member.path);
        }
      }
    }
    const token = ++st.thumbToken;
    for (let i = 0; i < paths.length; i += 20) {
      const chunk = paths.slice(i, i + 20);
      try {
        const raw = asJson(await api.call("lib_get_thumbs", JSON.stringify(chunk), 200));
        if (current !== st || token !== st.thumbToken) return;
        for (const key of Object.keys(raw || {})) {
          if (raw[key]) st.thumbs[key] = raw[key];
        }
      } catch (_) { /* 缩略图失败不影响分组与勾选 */ }
    }
    if (current === st && token === st.thumbToken) render();
  }

  async function load(st, refresh) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    st.message = "";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("lib_dup_plan", Number(st.threshold) || 8, !!refresh));
      if (current !== st) return;
      if (!raw.ok) {
        st.error = raw.msg || "近重复检测失败";
        st.data = null;
        st.sel = new Set();
      } else {
        st.data = raw;
        st.sel = new Set();
        for (const group of list(raw.groups)) {
          for (const member of list(group.members)) {
            if (!member.is_keeper) st.sel.add(String(member.id));
          }
        }
      }
    } catch (e) {
      if (current !== st) return;
      st.error = "近重复检测失败：" + String((e && e.message) || e);
      st.data = null;
      st.sel = new Set();
    }
    st.busy = false;
    render();
    loadThumbs(st);
  }

  async function recycleSelected(st) {
    if (!st || st.busy) return;
    const ids = selectedIds(st);
    if (!ids.length) {
      st.message = "先勾选要移入回收站的近似重复图片";
      render();
      return;
    }
    if (typeof window.confirmBox !== "function") {
      st.message = "确认框不可用，已取消";
      render();
      return;
    }
    const bytes = selectedBytes(st);
    let ok = false;
    try {
      ok = await window.confirmBox("将把已勾选的 " + ids.length + " 张图片（" + fmtBytes(bytes) +
        "）移入系统回收站，可从回收站还原；保留项不会被提交。只碰这些本地文件，不动模型库与标签。确认？");
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在移入回收站…";
    render();
    let deleted = 0, failed = 0, failedMsg = "";
    for (let i = 0; i < ids.length; i += 500) {
      const chunk = ids.slice(i, i + 500);
      try {
        const raw = asJson(await api.call("lib_delete_batch", JSON.stringify(chunk)));
        if (raw && raw.ok) deleted += Number(raw.deleted || 0);
        else { failed += chunk.length; failedMsg = (raw && raw.msg) || "请求失败"; }
      } catch (e) {
        failed += chunk.length;
        failedMsg = String((e && e.message) || e);
      }
    }
    if (current !== st) return;
    st.busy = false;
    st.result = "已移入回收站 " + deleted + " 张" +
      (failed ? "；" + failed + " 张失败" + (failedMsg ? "（" + failedMsg + "）" : "") : "");
    st.message = "";
    if (typeof window.libAfterBatchMutate === "function") {
      try { await window.libAfterBatchMutate(); } catch (_) { }
    }
    await load(st, false);
  }

  function open(options) {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog md-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "近重复图片");
    const st = {
      mask, dlg, data: null, error: "", busy: false, message: "", result: "",
      threshold: Number((options || {}).threshold) || 8,
      sel: new Set(), thumbs: {}, thumbTried: new Set(), thumbToken: 0, aiOff: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("media_duplicates", close,
        { group: "dialogs", kind: "info", title: "近重复图片", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    load(st, false);
  }

  window.CftMediaDuplicates = { open, close };
})();
