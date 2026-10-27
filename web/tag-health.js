/* 标签治理：同父级重复标签合并与未使用标签清理；所有写入二次确认。 */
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

  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function notifyChanged() {
    try {
      if (typeof window.libTagsChanged === "function") window.libTagsChanged();
      window.dispatchEvent(new CustomEvent("cft-tags-changed"));
    } catch (_) { }
  }

  function groupHtml(st, group, index) {
    const target = Number(st.mergeTargets[index] || group.suggested || 0);
    const tags = list(group.tags);
    const options = tags.map((t) => '<option value="' + escText(String(t.id)) + '"' +
      (Number(t.id) === target ? " selected" : "") + ">" + escText(t.name) +
      "（" + Number(t.count || 0) + "）</option>").join("");
    const rows = tags.map((t) => '<div class="tagd-tag">' +
      '<span class="tagd-tag-name">' + escText(t.name || "（空名）") + "</span>" +
      '<span class="appst-dim">' + Number(t.count || 0) + " 个条目" +
        (t.visible_count != null && Number(t.visible_count) !== Number(t.count)
          ? "（在场 " + Number(t.visible_count) + "）" : "") +
        (t.children ? " · " + Number(t.children) + " 个子标签" : "") + "</span></div>").join("");
    const affected = tags.filter((t) => Number(t.id) !== target)
      .reduce((sum, t) => sum + Number(t.count || 0), 0);
    return '<div class="tagd-group">' +
      '<div class="tagd-group-head"><span>' + escText(group.name || "（空名）") + "</span>" +
        (group.parent_id ? '<span class="appst-dim">父级 #' + Number(group.parent_id) + "</span>" : "") +
      "</div>" + rows +
      '<div class="tagd-merge"><label class="appst-check">合并目标 <select class="tagd-select" data-tag-target="' +
        index + '">' + options + "</select></label>" +
        '<button class="btn btn-tiny" type="button" data-tag-act="merge" data-group="' + index + '"' +
          (st.busy ? " disabled" : "") + ">合并其余 " + Math.max(0, tags.length - 1) + " 个</button>" +
        '<span class="appst-dim">约迁移 ' + affected + " 个条目关联</span>" +
      "</div></div>";
  }

  function descendants(tags, rootId) {
    const kids = {};
    for (const tag of tags) {
      const parent = tag.parent_id == null ? "" : String(tag.parent_id);
      if (parent) (kids[parent] = kids[parent] || []).push(tag.id);
    }
    const out = new Set();
    const walk = (id) => {
      for (const child of (kids[String(id)] || [])) {
        if (out.has(String(child))) continue;
        out.add(String(child));
        walk(child);
      }
    };
    walk(rootId);
    return out;
  }

  function parentOptions(st, tag) {
    const tags = list((st.health || {}).tags);
    const banned = descendants(tags, tag.id);
    banned.add(String(tag.id));
    return '<option value="">（根级）</option>' + tags.filter((item) => !banned.has(String(item.id)))
      .map((item) => '<option value="' + escText(String(item.id)) + '"' +
        (String((st.editForm || {}).parent || "") === String(item.id) ? " selected" : "") +
        ">" + escText(item.name || "（空名）") + "</option>").join("");
  }

  function previewHtml(preview) {
    if (!preview) return "";
    if (!preview.ok) return '<div class="appst-warn">' + escText(preview.msg || "预览失败") + "</div>";
    const bits = [];
    const changes = preview.changes || {};
    if (changes.name) bits.push("名称 " + (preview.tag.name || "（空）") + " → " + preview.name);
    if (changes.color) bits.push("颜色 " + (preview.tag.color || "无") + " → " + (preview.color || "无"));
    if (changes.parent) {
      bits.push("父级 " + (preview.tag.parent_id == null ? "根级" : "#" + preview.tag.parent_id) +
        " → " + (preview.parent_id == null ? "根级" : "#" + preview.parent_id));
    }
    if (!bits.length) bits.push("没有字段变化");
    let merge = "";
    if (preview.would_merge && preview.merge_target) {
      merge = '<div class="appst-warn">保存会合并到「' + escText(preview.merge_target.name) +
        "」：迁移 " + Number(preview.links_moved || 0) + " 条关联（已存在去重 " +
        Number(preview.deduped || 0) + " 条），" + Number(preview.children_moved || 0) +
        " 个子标签改挂到目标；来源标签会消失。</div>";
    }
    return '<div class="tagt-preview">' + bits.map(escText).join("；") +
      '<div class="appst-dim">全部用量 ' + Number(preview.usage || 0) + " 条（在场 " +
      Number(preview.visible_count || 0) + "）· 子标签 " + Number(preview.children || 0) + "</div>" +
      merge + list(preview.warnings).map((w) => '<div class="appst-warn">' + escText(w) + "</div>").join("") +
      "</div>";
  }

  function treeRow(st, tag, depth) {
    const edit = String(st.editId || "") === String(tag.id);
    const form = st.editForm || {};
    const color = String(tag.color || "");
    const editor = edit ? '<div class="tagt-edit">' +
      '<label class="appst-check">名称 <input class="input" data-tag-field="name" value="' +
        escText(form.name || "") + '"/></label>' +
      '<label class="appst-check">颜色 <input class="input" data-tag-field="color" placeholder="#rrggbb（留空=无）" value="' +
        escText(form.color || "") + '"/></label>' +
      '<label class="appst-check">父级 <select class="tagd-select" data-tag-field="parent">' +
        parentOptions(st, tag) + "</select></label>" +
      '<div class="tagt-edit-actions">' +
        '<button class="btn btn-tiny" type="button" data-tag-act="preview" data-id="' + escText(String(tag.id)) +
          '"' + (st.busy ? " disabled" : "") + ">预览影响</button>" +
        '<button class="btn btn-primary btn-tiny" type="button" data-tag-act="save" data-id="' +
          escText(String(tag.id)) + '"' +
          (st.busy || !st.editPreview || !st.editPreview.ok ? " disabled" : "") + ">保存</button>" +
        '<button class="btn btn-tiny" type="button" data-tag-act="cancel-edit">取消</button>' +
      "</div>" + previewHtml(st.editPreview) + "</div>" : "";
    return '<div class="tagt-row" style="padding-left:' + (8 + depth * 18) + 'px" data-tag-row="' +
      escText(String(tag.id)) + '"><span class="tagt-dot" style="background:' +
      escText(color || "transparent") + '"></span>' +
      '<span class="tagt-name">' + escText(tag.name || "（空名）") + "</span>" +
      '<span class="appst-dim">' + Number(tag.visible_count || 0) + " 在场 / " +
        Number(tag.count || 0) + " 关联" + (tag.children ? " · " + Number(tag.children) + " 子标签" : "") +
      "</span>" +
      '<button class="btn btn-tiny" type="button" data-tag-act="edit" data-id="' + escText(String(tag.id)) + '">编辑</button>' +
      '<button class="btn btn-tiny" type="button" data-tag-act="delete" data-id="' + escText(String(tag.id)) + '">删除</button>' +
      "</div>" + editor;
  }

  function treeHtml(st) {
    if (st.error) return '<div class="appst-error">' + escText(st.error) + "</div>";
    if (!st.health) return '<div class="appst-note">正在读取标签…</div>';
    const tags = list(st.health.tags);
    if (!tags.length) return '<div class="appst-note">还没有标签。先在资源详情里新建标签，再回来调整层级。</div>';
    const byId = {};
    tags.forEach((tag) => { byId[String(tag.id)] = tag; });
    const kids = {};
    const roots = [];
    tags.forEach((tag) => {
      const parent = tag.parent_id == null ? "" : String(tag.parent_id);
      if (parent && byId[parent]) (kids[parent] = kids[parent] || []).push(tag);
      else roots.push(tag);
    });
    const seen = new Set();
    const sortTags = (arr) => arr.sort((a, b) =>
      String(a.name || "").localeCompare(String(b.name || ""), "zh"));
    const walk = (tag, depth) => {
      if (seen.has(String(tag.id))) return "";
      seen.add(String(tag.id));
      const children = sortTags((kids[String(tag.id)] || []).slice());
      return treeRow(st, tag, depth) + children.map((child) => walk(child, depth + 1)).join("");
    };
    let html = sortTags(roots.slice()).map((tag) => walk(tag, 0)).join("");
    const rest = tags.filter((tag) => !seen.has(String(tag.id))).sort((a, b) =>
      String(a.name || "").localeCompare(String(b.name || ""), "zh"));
    if (rest.length) html += '<div class="appst-warn">以下标签处于异常的父级链中，先修正父级：</div>' +
      rest.map((tag) => treeRow(st, tag, 0)).join("");
    return '<div class="appst-summary">' +
        '<span class="appst-stat">标签 <b>' + tags.length + "</b></span>" +
        '<span class="appst-stat">父级缺失 <b>' + list(st.health.broken).length + "</b></span>" +
        '<span class="appst-stat warn">环 <b>' + list(st.health.cycles).length + "</b></span>" +
      "</div>" + html +
      (list(st.health.warnings).length ? '<div class="appst-warn">' +
        list(st.health.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function healthHtml(st) {    if (st.error) return '<div class="appst-error">' + escText(st.error) + "</div>";
    const h = st.health;
    if (!h) return '<div class="appst-note">正在读取标签…</div>';
    const totals = h.totals || {};
    const groups = list(h.groups);
    const unused = list(h.unused);
    const sel = st.cleanupSel || new Set();
    const groupRows = groups.map((g, i) => groupHtml(st, g, i)).join("");
    const unusedRows = unused.map((t) => {
      const can = !Number(t.children || 0);
      const id = String(t.id);
      return '<label class="appst-row appst-check' + (can ? "" : " tagd-disabled") + '">' +
        '<input type="checkbox" data-tag-unused="' + escText(id) + '"' +
          (can ? "" : " disabled") + (sel.has(id) ? " checked" : "") + "/>" +
        '<span class="appst-name">' + escText(t.name || "（空名）") +
          (can ? "" : "<small>仍有 " + Number(t.children) + " 个子标签，不能直接清理</small>") + "</span>" +
        '<span class="appst-dim">未使用</span></label>';
    }).join("");
    const broken = list(h.broken);
    const cycles = list(h.cycles);
    const level = (broken.length || cycles.length)
      ? '<div class="appst-warn">层级异常：父级缺失 ' + broken.length + " 个、环 " + cycles.length +
        " 个。" + broken.slice(0, 3).map((b) => " #" + Number(b.id) + " " + escText(b.name)).join("") +
        (cycles.length ? "；环：" + cycles.slice(0, 2).map((c) => list(c.names).map(escText).join(" ↔ ")).join("；") : "") +
        "</div>"
      : "";
    return '<div class="appst-summary">' +
        '<span class="appst-stat">标签 <b>' + Number(totals.tags || 0) + "</b></span>" +
        '<span class="appst-stat warn">重复组 <b>' + Number(totals.duplicate_groups || 0) + "</b></span>" +
        '<span class="appst-stat">重复标签 <b>' + Number(totals.duplicate_tags || 0) + "</b></span>" +
        '<span class="appst-stat">未使用 <b>' + Number(totals.unused || 0) + "</b></span>" +
        '<span class="appst-stat">可清理 <b>' + Number(totals.unused_cleanable || 0) + "</b></span>" +
      "</div>" + level +
      '<div class="appst-dim">重复标签组（同父级下仅大小写/空白不同）</div>' +
      '<div class="appst-list">' + (groupRows || '<div class="appst-dim">没有发现可合并的重复标签。</div>') + "</div>" +
      '<div class="appst-dim">未使用标签（不含仍有子标签的父级）</div>' +
      '<div class="appst-list">' + (unusedRows || '<div class="appst-dim">没有未使用的标签。</div>') + "</div>" +
      '<div class="appst-actions"><button class="btn btn-danger" type="button" data-tag-act="cleanup"' +
        ((st.busy || !sel.size) ? " disabled" : "") + ">清理选中（" + sel.size + "）</button>" +
        '<button class="btn" type="button" data-tag-act="refresh"' + (st.busy ? " disabled" : "") +
        ">重新检查</button></div>" +
      (list(h.warnings).length ? '<div class="appst-warn">' +
        list(h.warnings).map(escText).join("<br/>") + "</div>" : "");
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>标签治理</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<div class="tagd-tabs" role="tablist">' +
        '<button class="tagd-tab' + (st.tab === "tree" ? "" : " active") + '" type="button" role="tab" data-tag-tab="health">治理</button>' +
        '<button class="tagd-tab' + (st.tab === "tree" ? " active" : "") + '" type="button" role="tab" data-tag-tab="tree">标签树</button>' +
      "</div>" +
      '<p class="appst-lead">' + (st.tab === "tree"
        ? "调整标签的层级、名称与颜色；保存前先预览影响。只改标签表与关联，不碰媒体文件。"
        : "找出可合并的重复标签与未使用标签。合并只移动条目关联与子标签，" +
          "清理只删除未使用且无子标签的标签；都不碰媒体文件。") + "</p>" +
      '<div class="appst-body">' + (st.tab === "tree" ? treeHtml(st) : healthHtml(st)) + "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      (st.result ? '<div class="appst-result">' + escText(st.result) + "</div>" : "") +
      '<div class="rd-actions"><button class="btn appst-close" type="button">关闭</button></div>';
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    st.dlg.querySelectorAll("[data-tag-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        st.tab = btn.dataset.tagTab === "tree" ? "tree" : "health";
        st.editPreview = null;
        render();
      });
    });
    st.dlg.querySelectorAll("[data-tag-act]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const act = btn.dataset.tagAct;
        if (act === "refresh") load(st);
        else if (act === "merge") mergeGroup(st, Number(btn.dataset.group));
        else if (act === "cleanup") cleanup(st);
        else if (act === "edit") openEditor(st, Number(btn.dataset.id));
        else if (act === "delete") deleteTag(st, Number(btn.dataset.id));
        else if (act === "preview") previewEdit(st, Number(btn.dataset.id));
        else if (act === "save") saveEdit(st, Number(btn.dataset.id));
        else if (act === "cancel-edit") { st.editId = null; st.editPreview = null; render(); }
      });
    });
    st.dlg.querySelectorAll("[data-tag-field]").forEach((el) => {
      const handler = () => {
        if (!st.editForm) st.editForm = {};
        st.editForm[el.dataset.tagField] = el.value;
        clearPreview(st);
      };
      el.addEventListener("input", handler);
      el.addEventListener("change", handler);
    });
    st.dlg.querySelectorAll("[data-tag-target]").forEach((sel) => {
      sel.addEventListener("change", () => {
        st.mergeTargets[Number(sel.dataset.tagTarget)] = Number(sel.value);
      });
    });
    st.dlg.querySelectorAll("[data-tag-unused]").forEach((box) => {
      box.addEventListener("change", () => {
        if (!st.cleanupSel) st.cleanupSel = new Set();
        const id = box.dataset.tagUnused || "";
        if (box.checked) st.cleanupSel.add(id); else st.cleanupSel.delete(id);
        render();
      });
    });
    st.dlg.querySelectorAll(".appst-close").forEach((el) => {
      el.addEventListener("click", close);
    });
  }

  function clearPreview(st) {
    st.editPreview = null;
    const panel = st.dlg.querySelector(".tagt-preview");
    if (panel) panel.remove();
    const save = st.dlg.querySelector('[data-tag-act="save"]');
    if (save) save.disabled = true;
  }

  function openEditor(st, id) {
    const tag = list((st.health || {}).tags).find((item) => Number(item.id) === Number(id));
    if (!tag) return;
    st.editId = tag.id;
    st.editForm = {
      name: tag.name || "", color: tag.color || "",
      parent: tag.parent_id == null ? "" : String(tag.parent_id),
    };
    st.editPreview = null;
    st.message = "";
    render();
  }

  function currentParent(st) {
    const value = String((st.editForm || {}).parent || "").trim();
    return value ? Number(value) : -1;
  }

  async function previewEdit(st, id) {
    const form = st.editForm || {};
    const name = String(form.name || "").trim();
    if (!name) { st.message = "标签名不能为空"; render(); return; }
    st.busy = true;
    st.message = "正在预览影响…";
    render();
    try {
      const raw = asJson(await api.call("lib_tag_edit_preview", Number(id), name,
        String(form.color || ""), currentParent(st)));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.editPreview = null;
        st.message = raw.msg || "预览失败";
      } else {
        st.editPreview = raw;
        st.message = "";
      }
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.editPreview = null;
      st.message = "预览失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function saveEdit(st, id) {
    const preview = st.editPreview;
    if (!preview || !preview.ok) { st.message = "先点「预览影响」再保存"; render(); return; }
    const name = String((st.editForm || {}).name || "").trim();
    const color = String((st.editForm || {}).color || "");
    let text = "保存标签「" + (preview.tag.name || "") + "」的变更？只改标签表，不碰媒体文件。";
    if (preview.would_merge && preview.merge_target) {
      text = "保存会把「" + (preview.tag.name || "") + "」合并到「" + preview.merge_target.name +
        "」：迁移 " + Number(preview.links_moved || 0) + " 条关联（去重 " +
        Number(preview.deduped || 0) + " 条），" + Number(preview.children_moved || 0) +
        " 个子标签改挂到目标，来源标签消失。只改标签表，不碰媒体文件。确认？";
    }
    if (preview.cycle_reset) text += " 父级选择会形成环，保存时落回根级。";
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function" ? await window.confirmBox(text) : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在保存标签…";
    render();
    try {
      const raw = asJson(await api.call("lib_tag_save", Number(id), name, color,
        preview.parent_id == null ? -1 : Number(preview.parent_id)));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "保存失败";
        render();
        return;
      }
      st.result = preview.would_merge && preview.merge_target
        ? "已合并到「" + preview.merge_target.name + "」"
        : "已保存标签「" + name + "」";
      st.message = "";
      st.editId = null;
      st.editPreview = null;
      notifyChanged();
      await load(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "保存失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function deleteTag(st, id) {
    const tag = list((st.health || {}).tags).find((item) => Number(item.id) === Number(id));
    if (!tag) return;
    const text = "删除标签「" + (tag.name || "") + "」？会从 " + Number(tag.count || 0) +
      " 个条目移除关联；" + Number(tag.children || 0) +
      " 个子标签会上提到根级（不会删除子标签）。只改标签表，不碰媒体文件，且不可撤销。";
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function" ? await window.confirmBox(text) : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在删除标签…";
    render();
    try {
      const raw = asJson(await api.call("lib_tag_delete", Number(id)));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "删除失败";
        render();
        return;
      }
      st.result = "已删除标签「" + (tag.name || "") + "」";
      st.message = "";
      if (Number(st.editId) === Number(id)) { st.editId = null; st.editPreview = null; }
      notifyChanged();
      await load(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "删除失败：" + String((e && e.message) || e);
    }
    render();
  }

  async function load(st) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("lib_tag_health"));
      if (current !== st) return;
      if (!raw.ok) {
        st.error = raw.msg || "标签治理检查失败";
      } else {
        st.health = raw;
        st.cleanupSel = new Set();
        st.mergeTargets = {};
        st.editPreview = null;
        if (st.editId != null && !list(raw.tags).some((tag) => Number(tag.id) === Number(st.editId))) {
          st.editId = null;
          st.editForm = null;
        }
      }
    } catch (e) {
      if (current !== st) return;
      st.error = "标签治理检查失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
  }

  async function mergeGroup(st, index) {
    const group = list((st.health || {}).groups)[index];
    if (!group) return;
    const target = Number(st.mergeTargets[index] || group.suggested || 0);
    const tags = list(group.tags);
    const dst = tags.find((t) => Number(t.id) === target);
    const sources = tags.filter((t) => Number(t.id) !== target);
    if (!sources.length) { st.message = "这一组没有可合并的来源标签"; render(); return; }
    const affected = sources.reduce((sum, t) => sum + Number(t.count || 0), 0);
    const names = sources.map((t) => t.name).join("、");
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("将把「" + names + "」并入「" + (dst ? dst.name : "#" + target) +
          "」，影响 " + affected + " 个条目关联；只改标签表，不碰媒体文件。确认？")
        : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在合并标签…";
    st.result = "";
    render();
    let done = 0;
    let failure = null;
    try {
      for (const src of sources) {
        const raw = asJson(await api.call("lib_tag_merge", Number(src.id), target, true));
        if (!raw.ok) {
          failure = { name: src.name, msg: raw.msg || "合并失败" };
          break;
        }
        done++;
      }
    } catch (e) {
      failure = { name: "", msg: String((e && e.message) || e) };
    }
    if (current !== st) return;
    st.busy = false;
    if (failure) {
      st.message = "已合并 " + done + " 个；" + (failure.name ? "「" + failure.name + "」" : "") +
        "失败：" + failure.msg;
    } else {
      st.result = "已合并 " + done + " 个标签到「" + (dst ? dst.name : "#" + target) + "」";
    }
    notifyChanged();
    await load(st);
  }

  async function cleanup(st) {
    const ids = Array.from(st.cleanupSel || []);
    if (!ids.length) { st.message = "请先勾选要清理的未使用标签"; render(); return; }
    let ok = false;
    try {
      ok = typeof window.confirmBox === "function"
        ? await window.confirmBox("确认删除 " + ids.length + " 个未使用标签？只改标签表，" +
          "不碰媒体文件，且不可撤销。")
        : false;
    } catch (_) { ok = false; }
    if (!ok) return;
    st.busy = true;
    st.message = "正在清理未使用标签…";
    st.result = "";
    render();
    try {
      const raw = asJson(await api.call("lib_tag_cleanup", ids, true));
      if (current !== st) return;
      st.busy = false;
      if (!raw.ok) {
        st.message = raw.msg || "清理失败";
        render();
        return;
      }
      st.result = raw.msg || ("已删除 " + Number(raw.purged || 0) + " 个未使用标签");
      st.message = "";
      notifyChanged();
      await load(st);
      return;
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.message = "清理失败：" + String((e && e.message) || e);
    }
    render();
  }

  function open() {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog tagd-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "标签治理");
    const st = {
      mask, dlg, health: null, busy: false, error: "", message: "", result: "",
      mergeTargets: {}, cleanupSel: new Set(), aiOff: null,
      tab: "health", editId: null, editForm: null, editPreview: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("tag_health", close,
        { group: "dialogs", kind: "info", title: "标签治理", el: mask })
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

  window.CftTagHealth = { open, close };
})();
