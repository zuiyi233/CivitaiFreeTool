/* 关联发现 + 模型目录：发现作者系列/合集/推荐资源，按底模白名单生成下载计划。 */
(function () {
  "use strict";

  const t = (key, params) => (window.CFTI18n ? window.CFTI18n.t(key, params || {}) : key);
  const esc = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const list = (v) => (Array.isArray(v) ? v : []);
  const num = (v) => Number(v || 0) || 0;
  const icon = (name) => '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<use href="#i-' + name + '"/></svg>';
  const fmtSizeKb = (kb) => {
    const n = num(kb) * 1024;
    if (!n) return "—";
    if (typeof window.fmtSize === "function") return window.fmtSize(n);
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = n;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : v) + " " + units[i];
  };
  const fmtDate = (raw) => {
    if (!raw) return "—";
    const d = new Date(raw);
    if (isNaN(d.getTime())) return String(raw);
    try { return d.toLocaleDateString(); } catch (_) { return String(raw); }
  };
  const fmtClock = (ts) => {
    const n = num(ts);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return "—"; }
  };
  const itemKey = (item) => [item.model_id || "", item.version_id || "", item.file_id || ""].join(":");
  const groupRef = (kind, ref) => String(kind || "") + "|" + String(ref || "");
  const noteText = (note) => {
    if (!note) return "";
    if (typeof note === "string") return note;
    if (note.code) return t(note.code, note.params || {});
    return note.text || "";
  };
  const msgText = (raw, fallbackKey, params) => {
    if (raw && raw.msg_code) return t(raw.msg_code, raw.msg_params || {});
    if (raw && raw.msg) return raw.msg;
    return fallbackKey ? t(fallbackKey, params || {}) : "";
  };

  const REASON_KEYS = {
    base_not_allowed: "related.reason.base_not_allowed",
    paid: "related.reason.paid",
    too_old: "related.reason.too_old",
    low_downloads: "related.reason.low_downloads",
    no_versions: "related.reason.no_versions",
    local: "related.reason.local",
    local_hash: "related.reason.local_hash",
    update: "related.reason.local_other_version",
    ok: "related.reason.ok",
    required: "related.required",
    vae: "related.vae",
    optional: "related.optional",
  };
  const STATUS_KEYS = {
    eligible: "related.reason.ok",
    local: "related.reason.local",
    update_available: "related.reason.local_other_version",
    queued: "related.reason.queued",
    downloaded: "related.reason.downloaded",
    wanted_later: "related.reason.wanted_later",
    ignored: "related.reason.ignored",
    skipped_user: "related.reason.skipped_user",
    new: "related.reason.ok",
  };
  const statusText = (item) => {
    const status = item.status || "eligible";
    if (status === "skipped_policy" || status === "skipped_base" || status === "skipped_paid" ||
        status === "skipped_old" || status === "skipped_other") {
      const key = REASON_KEYS[item.reason] || "related.reason.base_not_allowed";
      return t(key);
    }
    return t(STATUS_KEYS[status] || "related.reason.ok");
  };
  const statusClass = (item) => {
    const status = item.status || "eligible";
    if (status === "eligible" || status === "new") return "ok";
    if (status === "local" || status === "update_available" || status === "downloaded") return "local";
    if (status === "queued") return "queued";
    if (status === "ignored" || status === "wanted_later" || status === "skipped_user") return "muted";
    return "warn";
  };
  const isSelectable = (item) => {
    if (!item || !item.version_id) return false;
    const status = item.status || "eligible";
    return status === "eligible" || status === "update_available" || status === "new";
  };
  const confidenceKey = (value) => {
    const v = String(value || "exact");
    if (v === "exact" || v === "high") return "related.confidence.exact";
    if (v === "medium") return "related.confidence.medium";
    return "related.confidence.low";
  };
  const kindLabel = (kind) => {
    const map = {
      collection: "related.group.collection",
      prefix: "related.group.prefix",
      tag: "related.group.tag",
      author: "related.group.author",
      recommended: "related.group.recommended",
      seed: "related.group.seed",
      image: "related.group.image",
      plan: "related.plan",
    };
    return t(map[kind] || "related.group.other");
  };
  const sourceLabel = (kind) => {
    const map = {
      seed: "catalog.source.seed",
      collection: "catalog.source.collection",
      prefix: "catalog.source.prefix",
      tag: "catalog.source.tag",
      author: "catalog.source.author",
      recommended: "catalog.source.recommended",
      image: "catalog.source.image",
      follow: "catalog.source.follow",
    };
    return map[kind] ? t(map[kind]) : String(kind || "");
  };

  const st = {
    open: false,
    discovering: false,
    jobId: "",
    progress: null,
    discover: null,
    error: "",
    groups: [],
    itemsByKey: new Map(),
    checked: new Set(),
    touched: new Set(),
    expanded: new Set(),
    enqueueing: false,
    startNow: true,
    confirm: null,
    message: "",
    follows: [],
    settings: null,
    settingsOpen: false,
    settingsBusy: false,
    settingsError: "",
    baseModels: [],
    options: { max_plan_gb: 0, catalog_auto_sync: false, workflow_download_enabled: true },
    policy: null,
    catalog: {
      loaded: false, loading: false, items: [], stats: {}, follows: [],
      query: "", status: "", base: "", source: "", error: "", message: "",
      busy: false, busyKind: "", page: 1, pageSize: 50, total: 0, pages: 1,
      autoSynced: false, searchTimer: null,
      alternatives: null, altLoading: false, altError: "", altModel: "",
    },
    tabPending: {
      loaded: false, loading: false, items: [], counts: {}, selected: new Set(),
      busy: false, error: "", unevaluated: 0,
    },
  };

  function toast(msg) {
    if (!msg) return;
    if (typeof window.showToast === "function") window.showToast(msg);
  }

  function isFollowing(kind, refId) {
    return list(st.follows).some((f) => f.kind === kind && String(f.ref_id) === String(refId));
  }

  function applyDefaults(items) {
    for (const item of list(items)) {
      const key = itemKey(item);
      if (st.touched.has(key)) continue;
      if (item.default_checked && isSelectable(item)) st.checked.add(key);
    }
  }

  function rebuildIndex() {
    st.itemsByKey = new Map();
    for (const group of st.groups) {
      for (const item of list(group.items)) {
        item._groupKind = group.kind;
        item._groupRef = group.ref;
        item._groupName = group.name;
        st.itemsByKey.set(itemKey(item), item);
      }
    }
  }

  function buildGroups(data) {
    const groups = [];
    const seed = data.model;
    if (seed) {
      groups.push({
        key: "seed", kind: "seed", ref: seed.model_id, name: t("related.seedModel"),
        confidence: "exact", items: [seed], open: true,
      });
    }
    const author = data.author;
    if (author && list(author.groups).length) {
      for (const g of author.groups) {
        const kind = g.kind === "author" ? "author" : g.kind;
        groups.push({
          key: "author:" + g.key, kind, ref: author.username + "|" + (g.name || ""),
          name: g.kind === "author" ? t("related.group.author") : g.name,
          confidence: g.confidence || "medium", count: g.count, items: null,
          username: author.username, followRef: author.username + "|" + (g.name || ""),
        });
      }
    }
    for (const c of list(data.collections)) {
      groups.push({
        key: "collection:" + c.id, kind: "collection", ref: c.id,
        name: c.name || ("#" + c.id), confidence: "exact", count: c.item_count,
        items: null, followRef: c.id,
      });
    }
    const recs = list(data.recommended);
    if (recs.length) {
      groups.push({
        key: "recommended", kind: "recommended", ref: seed ? seed.model_id : "",
        name: t("related.group.recommended"), confidence: "exact", items: recs, open: true,
      });
    }
    if (data.plan) {
      groups.push({
        key: "plan", kind: data.seed ? data.seed.kind : "plan",
        ref: data.seed ? data.seed.id : "", name: t("related.plan"), confidence: "exact",
        items: list(data.plan.items), open: true,
      });
    }
    return groups;
  }

  // ---------------- 面板渲染 ----------------

  function badge(text, cls, title) {
    return '<span class="rm-badge ' + (cls || "") + '"' +
      (title ? ' title="' + esc(title) + '"' : "") + ">" + esc(text) + "</span>";
  }

  function versionSelect(item) {
    const versions = list(item.versions);
    if (versions.length <= 1) return "";
    const current = String(item.version_id || "");
    const opts = versions.map((v) => {
      const vid = String(v.version_id || "");
      const blocked = v.allowed === false || v.paid === true;
      const label = [
        v.version_name || vid,
        v.base_model || "",
        v.paid ? t("related.versionPaid") : "",
        v.allowed === false ? t("related.versionBlocked") : "",
      ].filter(Boolean).join(" · ");
      return '<option value="' + esc(vid) + '"' + (vid === current ? " selected" : "") +
        (blocked && vid !== current ? " disabled" : "") + ">" + esc(label) + "</option>";
    }).join("");
    const total = num(item.versions_count);
    return '<div class="rm-item-version">' +
      '<select class="input rm-version-select" data-rm-version="' + esc(itemKey(item)) +
        '" aria-label="' + esc(t("related.versionPickLabel")) + '" title="' +
        esc(t("related.versionPickLabel")) + '">' + opts + "</select>" +
      (total > versions.length ? '<span class="rm-item-vcount">' +
        esc(t("related.versionsTotal", { count: total })) + "</span>" : "") +
      "</div>";
  }

  function itemRow(item) {
    const key = itemKey(item);
    const checked = st.checked.has(key);
    const selectable = isSelectable(item);
    const base = item.base_model || "";
    const tags = [];
    if (item.type) tags.push(badge(item.type, "type"));
    if (base) tags.push(badge(base, item.status === "skipped_base" ? "warn" : "base"));
    if (item.is_vae) tags.push(badge(t("related.vae"), "vae"));
    if (item.is_required) tags.push(badge(t("related.required"), "req"));
    if (item.component_type && !item.is_vae && !item.is_required) tags.push(badge(item.component_type, "type"));
    if (item.is_workflow || (item.type && String(item.type).toLowerCase() === "workflows")) {
      tags.push(badge(t("related.workflow"), "type"));
    }
    if (item.local_hint === "name" || item.local_hint === "size") {
      tags.push(badge(t("related.localHint." + item.local_hint), "warn", item.local_hint_path || ""));
    }
    if (item.manual) tags.push(badge(t("related.manualVersion"), "kind"));
    const sub = [];
    if (item.version_name) sub.push(item.version_name);
    if (item.size_kb) sub.push(fmtSizeKb(item.size_kb));
    if (item.published_at) sub.push(fmtDate(item.published_at));
    if (item.file_name) sub.push(item.file_name);
    const url = item.url || "";
    return '<div class="rm-item' + (checked ? " checked" : "") + '" data-rm-item="' + esc(key) + '">' +
      '<label class="rm-check"><input type="checkbox" data-rm-check="' + esc(key) + '"' +
        (checked ? " checked" : "") + (selectable ? "" : " disabled") +
        ' aria-label="' + esc(item.name || "") + '"/></label>' +
      '<div class="rm-item-main">' +
        '<div class="rm-item-name" title="' + esc(item.name || "") + '">' + esc(item.name || "—") + "</div>" +
        '<div class="rm-item-sub">' + esc(sub.join(" · ")) + "</div>" +
        versionSelect(item) +
      "</div>" +
      '<div class="rm-item-tags">' + tags.join("") + "</div>" +
      '<div class="rm-item-status ' + statusClass(item) + '">' + esc(statusText(item)) + "</div>" +
      (url ? '<button class="icon-btn rm-item-open" type="button" data-rm-open="' + esc(url) +
        '" aria-label="' + esc(t("related.openModel")) + '" title="' + esc(t("related.openModel")) + '">' +
        icon("external") + "</button>" : "") +
      "</div>";
  }

  function groupHeader(group) {
    const open = st.expanded.has(group.key);
    const count = group.items ? group.items.length : num(group.count);
    const followable = ["collection", "prefix", "tag", "author"].includes(group.kind);
    const followRef = group.followRef || group.ref;
    const following = followable && isFollowing(group.kind, followRef);
    const actions = [];
    if (group.items && group.items.length) {
      actions.push('<button class="btn btn-tiny" type="button" data-rm-selall="' + esc(group.key) + '">' +
        esc(t("related.selectAll")) + "</button>");
      actions.push('<button class="btn btn-tiny" type="button" data-rm-selnone="' + esc(group.key) + '">' +
        esc(t("related.selectNone")) + "</button>");
    }
    if (followable) {
      actions.push('<button class="btn btn-tiny rm-follow' + (following ? " active" : "") +
        '" type="button" data-rm-follow="' + esc(group.kind) + '" data-rm-follow-ref="' + esc(followRef) +
        '" data-rm-follow-name="' + esc(group.name || "") + '" aria-pressed="' + (following ? "true" : "false") +
        '" title="' + esc(t("related.followHint")) + '">' + icon("star") +
        "<span>" + esc(following ? t("related.following") : t("related.follow")) + "</span></button>");
    }
    return '<div class="rm-group-head">' +
      '<button class="rm-group-toggle" type="button" data-rm-toggle="' + esc(group.key) +
        '" aria-expanded="' + (open ? "true" : "false") + '">' +
        '<svg class="ic rm-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
        'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><use href="#i-chevron-down"/></svg>' +
        '<span class="rm-group-name">' + esc(group.name || kindLabel(group.kind)) + "</span>" +
        badge(kindLabel(group.kind), "kind") +
        (count ? badge(t("related.groupCount", { count: count }), "count") : "") +
        (group.confidence && group.confidence !== "exact" ? badge(t(confidenceKey(group.confidence)), "conf") : "") +
      "</button>" +
      '<div class="rm-group-actions">' + actions.join("") + "</div>" +
      "</div>";
  }

  function groupBody(group) {
    const open = st.expanded.has(group.key);
    if (!open) return "";
    if (group.loading) return '<div class="rm-group-note">' + esc(t("related.groupLoading")) + "</div>";
    if (group.error) return '<div class="rm-group-note error">' + esc(group.error) + "</div>";
    if (!group.items) return "";
    if (!group.items.length) return '<div class="rm-group-note">' + esc(t("related.groupEmpty")) + "</div>";
    const notes = list(group.notes).map((n) => '<div class="rm-group-note">' + esc(noteText(n)) + "</div>").join("");
    return '<div class="rm-items">' + group.items.map(itemRow).join("") + "</div>" +
      (group.note ? '<div class="rm-group-note">' + esc(group.note) + "</div>" : "") + notes;
  }

  function seedCard(model) {
    if (!model) return "";
    const base = model.base_model || "";
    const tags = [];
    if (model.type) tags.push(badge(model.type, "type"));
    if (base) tags.push(badge(base, model.status === "skipped_base" ? "warn" : "base"));
    if (model.creator) tags.push(badge(model.creator, "creator"));
    if (model.is_workflow) tags.push(badge(t("related.workflow"), "type"));
    return '<div class="rm-seed-card">' +
      '<div class="rm-seed-main">' +
        '<div class="rm-seed-name">' + esc(model.name || "—") + "</div>" +
        '<div class="rm-seed-tags">' + tags.join("") + "</div>" +
      "</div>" +
      '<div class="rm-seed-status ' + statusClass(model) + '">' + esc(statusText(model)) + "</div>" +
      (model.url ? '<button class="btn btn-tiny" type="button" data-rm-open="' + esc(model.url) + '">' +
        esc(t("related.openModel")) + "</button>" : "") +
      "</div>";
  }

  function selectedSummary() {
    let count = 0, sizeKb = 0;
    for (const key of st.checked) {
      const item = st.itemsByKey.get(key);
      if (!item) continue;
      count++;
      sizeKb += num(item.size_kb);
    }
    return { count: count, sizeKb: sizeKb };
  }

  function progressText() {
    const p = st.progress || {};
    const stage = String(p.stage || "seed");
    let text = t("related.stage." + stage);
    if (num(p.total)) text += " (" + num(p.current) + "/" + num(p.total) + ")";
    return text;
  }

  function renderPanel() {
    const panel = document.getElementById("relatedPanel");
    if (!panel) return;
    panel.hidden = !st.open;
    const openBtn = document.getElementById("btnRelatedDiscover");
    if (openBtn) openBtn.setAttribute("aria-expanded", String(st.open));
    const status = document.getElementById("rmStatus");
    const body = document.getElementById("rmBody");
    if (!status || !body) return;
    const discoverBtn = document.getElementById("rmDiscover");
    if (discoverBtn) {
      discoverBtn.disabled = st.discovering;
      discoverBtn.textContent = st.discovering ? t("related.discovering") : t("related.discover");
    }
    const cancelBtn = document.getElementById("rmCancel");
    if (cancelBtn) cancelBtn.hidden = !st.discovering;
    if (!st.open) return;
    rebuildIndex();
    status.textContent = st.message || "";
    status.className = "rm-status" + (st.error ? " error" : "");
    if (st.error) status.textContent = st.error;
    if (st.discovering) {
      body.innerHTML = '<div class="rm-empty rm-progress"><span class="rm-spinner" aria-hidden="true"></span>' +
        esc(progressText()) + "</div>";
      return;
    }
    const data = st.discover;
    if (!data) {
      body.innerHTML = '<div class="rm-empty">' + esc(t("related.subtitle")) + "</div>";
      return;
    }
    const parts = [];
    if (data.model) parts.push(seedCard(data.model));
    if (data.collection) {
      const c = data.collection;
      const src = (data.collection_items || {}).source || "none";
      parts.push('<div class="rm-seed-card"><div class="rm-seed-main">' +
        '<div class="rm-seed-name">' + esc(c.name || ("#" + (c.id || ""))) + "</div>" +
        '<div class="rm-seed-tags">' + badge(kindLabel("collection"), "kind") +
        badge(t("related.collectionSource." + (["api", "trpc", "author_fallback", "none"].includes(src) ? src : "none")), "conf") +
        "</div></div>" +
        (c.id ? '<button class="btn btn-tiny" type="button" data-rm-open="' +
          esc("https://civitai.com/collections/" + c.id) + '">' + esc(t("related.openCollection")) + "</button>" : "") +
        "</div>");
    }
    if (data.author && data.author.username && !data.model) {
      parts.push('<div class="rm-seed-card"><div class="rm-seed-main">' +
        '<div class="rm-seed-name">' + esc(data.author.username) + "</div>" +
        '<div class="rm-seed-tags">' + badge(kindLabel("author"), "kind") +
        badge(t("related.groupCount", { count: num(data.author.total) }), "count") + "</div></div>" +
        '<button class="btn btn-tiny" type="button" data-rm-open="' +
        esc("https://civitai.com/user/" + data.author.username) + '">' + esc(t("related.openAuthor")) + "</button>" +
        "</div>");
    }
    for (const note of list(data.notes)) {
      parts.push('<div class="rm-note">' + esc(noteText(note)) + "</div>");
    }
    if (data.model && !list(data.collections).length) {
      parts.push('<div class="rm-note">' + esc(t("related.noCollections")) + "</div>");
    }
    if (data.model && !list(data.recommended).length) {
      parts.push('<div class="rm-note">' + esc(t("related.noRecommended")) + "</div>");
    }
    if (!st.groups.length) {
      parts.push('<div class="rm-empty">' + esc(t("related.groupEmpty")) + "</div>");
    }
    for (const group of st.groups) {
      parts.push('<section class="rm-group" data-rm-group="' + esc(group.key) + '">' +
        groupHeader(group) + groupBody(group) + "</section>");
    }
    const summary = selectedSummary();
    const maxGb = num(st.options.max_plan_gb);
    parts.push('<div class="rm-footer">' +
      '<span class="rm-footer-info">' + esc(t("related.selectedCount", { count: summary.count })) +
        (summary.sizeKb ? " · " + esc(t("related.totalSize", { size: fmtSizeKb(summary.sizeKb) })) : "") +
      "</span>" +
      '<span class="rm-footer-hint">' + esc(maxGb > 0 ? t("related.maxPlanHint", { max: maxGb }) : t("related.planHint")) + "</span>" +
      '<label class="rm-check-row rm-start-row"><input type="checkbox" id="rmStartNow"' +
        (st.startNow ? " checked" : "") + '/><span>' + esc(t("related.startNow")) + "</span></label>" +
      '<button class="btn btn-primary" type="button" id="rmEnqueue"' +
        (st.enqueueing || !summary.count ? " disabled" : "") + ">" +
        icon("download") + "<span>" +
        esc(st.enqueueing ? t("related.enqueueing") : t("related.enqueue")) + "</span></button>" +
      "</div>");
    body.innerHTML = parts.join("");
  }

  // ---------------- 发现流程 ----------------

  function applyDiscover(raw) {
    st.discover = raw;
    st.groups = buildGroups(raw);
    for (const group of st.groups) {
      if (group.items) applyDefaults(group.items);
      if (group.open) st.expanded.add(group.key);
    }
    st.follows = list(raw.follows);
    if (raw.options) st.options = Object.assign({}, st.options, raw.options);
    if (raw.policy) st.policy = raw.policy;
  }

  function pollDiscover(jobId) {
    return new Promise((resolve, reject) => {
      const tick = async () => {
        if (!st.discovering || st.jobId !== jobId) { resolve({ cancelled: true }); return; }
        try {
          const state = asJson(await api.call("related_discover_state", jobId));
          if (!state.ok) { reject(new Error(msgText(state, "related.discoverFailed", { msg: "" }))); return; }
          if (state.progress) { st.progress = state.progress; renderPanel(); }
          if (state.status === "done") { resolve(state.result || {}); return; }
          if (state.status === "cancelled") { resolve({ cancelled: true }); return; }
          if (state.status === "error") {
            reject(new Error(msgText({ msg_code: state.error_code, msg_params: state.error_params, msg: state.error },
              "related.discoverFailed", { msg: "" })));
            return;
          }
          if (state.status === "missing") {
            reject(new Error(msgText(state, "related.discoverFailed", { msg: "" })));
            return;
          }
          setTimeout(tick, 350);
        } catch (e) { reject(e); }
      };
      setTimeout(tick, 200);
    });
  }

  async function runDiscover() {
    const input = document.getElementById("rmSeedUrl");
    const url = String((input && input.value) || "").trim();
    if (!url) {
      st.error = t("related.emptySeed");
      renderPanel();
      return;
    }
    st.discovering = true;
    st.error = "";
    st.message = "";
    st.discover = null;
    st.groups = [];
    st.checked.clear();
    st.touched.clear();
    st.expanded.clear();
    st.progress = { stage: "seed" };
    st.jobId = "";
    renderPanel();
    try {
      const started = asJson(await api.call("related_discover_start", url));
      if (!started.ok) throw new Error(msgText(started, "related.discoverFailed", { msg: "" }));
      st.jobId = started.job_id || "";
      const raw = await pollDiscover(st.jobId);
      if (raw.cancelled) {
        st.message = t("related.cancelled");
      } else if (!raw.ok) {
        throw new Error(msgText(raw, "related.discoverFailed", { msg: "" }));
      } else {
        applyDiscover(raw);
      }
    } catch (e) {
      st.error = t("related.discoverFailed", { msg: String((e && e.message) || e) });
    }
    st.discovering = false;
    st.jobId = "";
    st.progress = null;
    renderPanel();
  }

  async function cancelDiscover() {
    const jobId = st.jobId;
    st.discovering = false;
    st.jobId = "";
    st.progress = null;
    st.message = t("related.cancelled");
    renderPanel();
    if (jobId) {
      try { await api.call("related_discover_cancel", jobId); } catch (_) { /* ignore */ }
    }
  }

  async function ensureGroup(group) {
    if (!group || group.items || group.loading) return;
    group.loading = true;
    group.error = "";
    renderPanel();
    try {
      const raw = asJson(await api.call("related_group", group.kind, group.ref));
      if (!raw.ok) throw new Error(msgText(raw, "related.groupFailed"));
      group.items = list((raw.plan || {}).items);
      group.note = raw.note || "";
      group.notes = list(raw.notes);
      if (raw.confidence) group.confidence = raw.confidence;
      if (raw.follows) st.follows = list(raw.follows);
      applyDefaults(group.items);
    } catch (e) {
      group.error = String((e && e.message) || e);
    }
    group.loading = false;
    renderPanel();
  }

  async function switchVersion(select) {
    const key = select.dataset.rmVersion;
    const item = st.itemsByKey.get(key);
    if (!item) return;
    const versionId = select.value;
    if (!versionId || versionId === String(item.version_id || "")) return;
    const group = st.groups.find((g) => list(g.items).includes(item));
    const wasChecked = st.checked.has(key);
    select.disabled = true;
    try {
      const raw = asJson(await api.call("related_evaluate", item.model_id, versionId,
        item._groupKind || item.kind || "model"));
      if (!raw.ok) throw new Error(msgText(raw, "related.evaluateFailed", { msg: "" }));
      const fresh = raw.item || {};
      const merged = Object.assign({}, item, fresh, {
        _groupKind: item._groupKind, _groupRef: item._groupRef, _groupName: item._groupName,
      });
      const newKey = itemKey(merged);
      st.checked.delete(key);
      st.touched.delete(key);
      if (group) {
        const idx = group.items.indexOf(item);
        if (idx >= 0) group.items[idx] = merged;
      }
      if (isSelectable(merged) && (wasChecked || merged.default_checked)) st.checked.add(newKey);
      st.touched.add(newKey);
      st.message = t("related.versionSwitched", { name: merged.version_name || versionId });
    } catch (e) {
      st.message = t("related.evaluateFailed", { msg: String((e && e.message) || e) });
    }
    renderPanel();
  }

  function renderConfirm() {
    let mask = document.getElementById("rmConfirmMask");
    if (!mask) {
      mask = document.createElement("div");
      mask.id = "rmConfirmMask";
      mask.className = "rm-mask";
      mask.hidden = true;
      document.body.appendChild(mask);
    }
    const c = st.confirm;
    mask.hidden = !c;
    if (!c) { mask.innerHTML = ""; return; }
    mask.innerHTML = '<div class="rm-dialog rm-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="rmConfirmTitle">' +
      '<div class="rm-dialog-head"><h3 id="rmConfirmTitle">' + esc(t("related.confirmTitle")) + "</h3></div>" +
      '<div class="rm-dialog-body"><p class="rm-confirm-text">' +
        esc(t("related.confirmOverLimit", { total: fmtSizeKb(c.total_kb), max: num(c.max_gb) })) +
      "</p></div>" +
      '<div class="rm-dialog-actions">' +
        '<button class="btn" type="button" id="rmConfirmCancel">' + esc(t("related.cancel")) + "</button>" +
        '<button class="btn btn-primary" type="button" id="rmConfirmOk">' + esc(t("related.confirmOk")) + "</button>" +
      "</div></div>";
  }

  async function enqueueChecked(confirm) {
    const items = [];
    for (const key of st.checked) {
      const item = st.itemsByKey.get(key);
      if (!item || !isSelectable(item)) continue;
      items.push({
        model_id: item.model_id, version_id: item.version_id, file_id: item.file_id || "",
        size_kb: num(item.size_kb),
        source_kind: item._groupKind || item.kind || "", source_ref: item._groupRef || "",
        source_name: item._groupName || "", reason: item.reason || "",
      });
    }
    if (!items.length) {
      st.message = t("related.enqueueNone");
      renderPanel();
      return;
    }
    st.enqueueing = true;
    st.message = "";
    renderPanel();
    try {
      const options = { max_gb: num(st.options.max_plan_gb), confirm: !!confirm, start: st.startNow };
      const raw = asJson(await api.call("related_enqueue", items, options));
      if (raw.needs_confirm) {
        st.confirm = { total_kb: num(raw.total_kb), max_gb: num(raw.max_gb),
          retry: () => enqueueChecked(true) };
        st.enqueueing = false;
        renderConfirm();
        renderPanel();
        return;
      }
      if (!raw.ok && !raw.added) throw new Error(msgText(raw, "related.enqueueFailedMsg", { msg: "" }));
      const parts = [t("related.enqueueDone", { added: num(raw.added) })];
      if (num(raw.skipped)) parts.push(t("related.enqueueSkipped", { count: num(raw.skipped) }));
      if (num(raw.failed)) parts.push(t("related.enqueueFailed", { count: num(raw.failed) }));
      if (raw.started === false && num(raw.added)) parts.push(t("related.enqueuePaused"));
      st.message = parts.join(" · ");
      toast(st.message);
      for (const res of list(raw.items)) {
        if (!res.ok) continue;
        const key = [res.model_id, res.version_id, ""].join(":");
        const item = st.itemsByKey.get(key);
        if (item) item.status = "queued";
      }
      if (st.catalog.loaded) loadCatalog();
    } catch (e) {
      st.message = t("related.enqueueFailedMsg", { msg: String((e && e.message) || e) });
    }
    st.enqueueing = false;
    renderPanel();
  }

  async function toggleFollow(button) {
    const kind = button.dataset.rmFollow;
    const ref = button.dataset.rmFollowRef;
    const name = button.dataset.rmFollowName || "";
    const following = isFollowing(kind, ref);
    try {
      const raw = asJson(await api.call(following ? "catalog_unfollow" : "catalog_follow", kind, ref, name));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      st.follows = list(raw.follows);
      toast(t(following ? "related.unfollow" : "related.following"));
      renderPanel();
      if (st.catalog.loaded) loadCatalog();
    } catch (e) {
      toast(String((e && e.message) || e));
    }
  }

  function setGroupChecked(groupKey, mode) {
    const group = st.groups.find((g) => g.key === groupKey);
    if (!group) return;
    for (const item of list(group.items)) {
      const key = itemKey(item);
      if (!isSelectable(item)) continue;
      st.touched.add(key);
      if (mode === "all") st.checked.add(key);
      else if (mode === "none") st.checked.delete(key);
      else if (mode === "allowed") {
        if (item.status === "eligible" || item.status === "update_available" || item.status === "new") st.checked.add(key);
        else st.checked.delete(key);
      }
    }
    renderPanel();
  }

  // ---------------- 策略设置 ----------------

  function settingsDialog() {
    return document.getElementById("rmSettingsMask");
  }

  function renderSettings() {
    const mask = settingsDialog();
    if (!mask) return;
    mask.hidden = !st.settingsOpen;
    if (!st.settingsOpen) return;
    const s = st.settings || {};
    const policy = s.policy || {};
    const defaults = s.plan_defaults || {};
    const options = Object.assign({}, st.options, s.options || {});
    const mode = policy.mode || "allow";
    const pick = policy.version_pick || "newest_allowed_base";
    const listText = list(policy.list).join("\n");
    const overridesText = list(policy.overrides).length ? JSON.stringify(policy.overrides, null, 2) : "";
    const chips = list(st.baseModels).map((name) => {
      const active = list(policy.list).some((x) => String(x).toLowerCase() === String(name).toLowerCase());
      return '<button class="rm-chip' + (active ? " active" : "") + '" type="button" data-rm-chip="' +
        esc(name) + '" aria-pressed="' + (active ? "true" : "false") + '">' + esc(name) + "</button>";
    }).join("");
    mask.innerHTML = '<div class="rm-dialog" role="dialog" aria-modal="true" aria-labelledby="rmSettingsTitle">' +
      '<div class="rm-dialog-head"><h3 id="rmSettingsTitle">' + esc(t("related.settingsTitle")) + "</h3>" +
        '<button class="icon-btn" type="button" data-rm-settings-close aria-label="' + esc(t("related.close")) + '">' +
        icon("x") + "</button></div>" +
      '<div class="rm-dialog-body">' +
        (st.settingsError ? '<div class="rm-note error">' + esc(st.settingsError) + "</div>" : "") +
        '<div class="rm-field"><label for="rmPolicyMode">' + esc(t("related.policyMode")) + "</label>" +
          '<select class="input" id="rmPolicyMode">' +
            ["allow", "deny", "off"].map((v) => '<option value="' + v + '"' + (mode === v ? " selected" : "") + ">" +
              esc(t("related.policyMode." + v)) + "</option>").join("") +
          "</select></div>" +
        '<div class="rm-field"><label for="rmPolicyList">' + esc(t("related.policyList")) + "</label>" +
          '<p class="rm-field-hint">' + esc(t("related.policyListHint")) + "</p>" +
          '<textarea class="input" id="rmPolicyList" rows="6" spellcheck="false">' + esc(listText) + "</textarea>" +
          '<div class="rm-chips-row"><button class="btn btn-tiny" type="button" id="rmLoadBaseModels">' +
            esc(t("related.loadBaseModels")) + "</button></div>" +
          '<div class="rm-chips" id="rmBaseChips">' + chips + "</div></div>" +
        '<div class="rm-field"><label for="rmPolicyOverrides">' + esc(t("related.overrides")) + "</label>" +
          '<p class="rm-field-hint">' + esc(t("related.overridesHint")) + "</p>" +
          '<textarea class="input rm-io-area" id="rmPolicyOverrides" rows="3" spellcheck="false">' +
            esc(overridesText) + "</textarea></div>" +
        '<div class="rm-field"><label for="rmVersionPick">' + esc(t("related.versionPick")) + "</label>" +
          '<select class="input" id="rmVersionPick">' +
            ["newest_allowed_base", "latest_only_if_allowed"].map((v) => '<option value="' + v + '"' +
              (pick === v ? " selected" : "") + ">" + esc(t("related.versionPick." + v)) + "</option>").join("") +
          "</select>" +
          '<p class="rm-field-hint">' + esc(t("related.versionPickHint")) + "</p></div>" +
        '<div class="rm-field-row">' +
          '<div class="rm-field"><label for="rmMaxAge">' + esc(t("related.maxAge")) + "</label>" +
            '<input class="input" id="rmMaxAge" type="number" min="0" step="1" value="' +
            esc(num(policy.max_age_months)) + '"/></div>' +
          '<div class="rm-field"><label for="rmMinDownloads">' + esc(t("related.minDownloads")) + "</label>" +
            '<input class="input" id="rmMinDownloads" type="number" min="0" step="100" value="' +
            esc(num(policy.min_downloads)) + '"/></div>' +
          '<div class="rm-field"><label for="rmMaxPlanGb">' + esc(t("related.maxPlanGb")) + "</label>" +
            '<input class="input" id="rmMaxPlanGb" type="number" min="0" step="0.5" value="' +
            esc(num(options.max_plan_gb)) + '"/></div>' +
        "</div>" +
        '<label class="rm-check-row"><input type="checkbox" id="rmExcludeEarly"' +
          (policy.exclude_early_access !== false ? " checked" : "") + "/><span>" +
          esc(t("related.excludeEarlyAccess")) + "</span></label>" +
        '<label class="rm-check-row"><input type="checkbox" id="rmWorkflowEnabled"' +
          (options.workflow_download_enabled !== false ? " checked" : "") + "/><span>" +
          esc(t("related.workflowDownloadEnabled")) + "</span></label>" +
        '<label class="rm-check-row"><input type="checkbox" id="rmCatalogAutoSync"' +
          (options.catalog_auto_sync ? " checked" : "") + "/><span>" +
          esc(t("related.catalogAutoSync")) + "</span></label>" +
        '<fieldset class="rm-fieldset"><legend>' + esc(t("related.planDefaults")) + "</legend>" +
          '<label class="rm-check-row"><input type="checkbox" id="rmIncludeRequired"' +
            (defaults.include_required !== false ? " checked" : "") + "/><span>" +
            esc(t("related.includeRequired")) + "</span></label>" +
          '<label class="rm-check-row"><input type="checkbox" id="rmIncludeVae"' +
            (defaults.include_vae !== false ? " checked" : "") + "/><span>" +
            esc(t("related.includeVae")) + "</span></label>" +
          '<label class="rm-check-row"><input type="checkbox" id="rmIncludeOptional"' +
            (defaults.include_optional ? " checked" : "") + "/><span>" +
            esc(t("related.includeOptional")) + "</span></label>" +
        "</fieldset>" +
        '<fieldset class="rm-fieldset"><legend>' + esc(t("related.tabNewAutoDownload")) + "</legend>" +
          '<p class="rm-field-hint">' + esc(t("related.tabNewAutoDownloadHint")) + "</p>" +
          '<label class="rm-check-row"><input type="checkbox" id="rmTabNewAuto"' +
            (options.tab_new_auto_download ? " checked" : "") + "/><span>" +
            esc(t("related.tabNewAutoDownload")) + "</span></label>" +
          '<label class="rm-check-row"><input type="checkbox" id="rmTabNewRequireBase"' +
            (options.tab_new_auto_download_require_base !== false ? " checked" : "") + "/><span>" +
            esc(t("related.tabNewRequireBase")) + "</span></label>" +
          '<label class="rm-check-row"><input type="checkbox" id="rmTabNewFollowedOnly"' +
            (options.tab_new_auto_download_followed_only ? " checked" : "") + "/><span>" +
            esc(t("related.tabNewFollowedOnly")) + "</span></label>" +
          '<div class="rm-field"><label for="rmTabNewMinDwell">' + esc(t("related.tabNewMinDwell")) + "</label>" +
            '<input class="input" id="rmTabNewMinDwell" type="number" min="0" step="1" value="' +
            esc(num(options.tab_new_auto_download_min_dwell_s)) + '"/></div>' +
          '<label class="rm-check-row"><input type="checkbox" id="rmTabNewAutoClose"' +
            (options.tab_new_auto_close_downloaded ? " checked" : "") + "/><span>" +
            esc(t("related.tabNewAutoClose")) + "</span></label>" +
        "</fieldset>" +
        '<div class="rm-field"><label for="rmPolicyIO">' + esc(t("related.importExport")) + "</label>" +
          '<p class="rm-field-hint">' + esc(t("related.importExportHint")) + "</p>" +
          '<textarea class="input rm-io-area" id="rmPolicyIO" rows="3" spellcheck="false"></textarea>' +
          '<div class="rm-chips-row">' +
            '<button class="btn btn-tiny" type="button" id="rmExportSettings">' + esc(t("related.exportSettings")) + "</button>" +
            '<button class="btn btn-tiny" type="button" id="rmImportSettings">' + esc(t("related.importSettings")) + "</button>" +
          "</div></div>" +
      "</div>" +
      '<div class="rm-dialog-actions">' +
        '<button class="btn rm-reset-btn" type="button" id="rmSettingsReset"' +
          (st.settingsBusy ? " disabled" : "") + ">" + esc(t("related.resetDefaults")) + "</button>" +
        '<span class="rm-spacer"></span>' +
        '<button class="btn" type="button" data-rm-settings-close>' + esc(t("related.cancel")) + "</button>" +
        '<button class="btn btn-primary" type="button" id="rmSettingsSave"' +
          (st.settingsBusy ? " disabled" : "") + ">" +
          esc(st.settingsBusy ? t("related.saving") : t("related.save")) + "</button>" +
      "</div></div>";
  }

  async function openSettings() {
    st.settingsOpen = true;
    st.settingsError = "";
    renderSettings();
    try {
      const raw = asJson(await api.call("related_settings"));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      st.settings = raw;
      st.baseModels = list(raw.base_models);
      if (raw.options) st.options = Object.assign({}, st.options, raw.options);
    } catch (e) {
      st.settingsError = String((e && e.message) || e);
    }
    renderSettings();
  }

  function closeSettings() {
    st.settingsOpen = false;
    renderSettings();
  }

  function readSettingsForm() {
    const mask = settingsDialog();
    if (!mask) return null;
    const val = (id) => {
      const el = mask.querySelector("#" + id);
      return el ? el.value : "";
    };
    const checked = (id) => {
      const el = mask.querySelector("#" + id);
      return !!(el && el.checked);
    };
    const names = val("rmPolicyList").split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    let overrides = [];
    const rawOverrides = val("rmPolicyOverrides").trim();
    if (rawOverrides) {
      try {
        overrides = JSON.parse(rawOverrides);
      } catch (_) {
        throw new Error(t("related.overridesInvalid"));
      }
      if (!Array.isArray(overrides)) throw new Error(t("related.overridesInvalid"));
    }
    return {
      policy: {
        mode: val("rmPolicyMode") || "allow",
        list: names,
        overrides: overrides,
        version_pick: val("rmVersionPick") || "newest_allowed_base",
        max_age_months: num(val("rmMaxAge")),
        min_downloads: num(val("rmMinDownloads")),
        exclude_early_access: checked("rmExcludeEarly"),
      },
      plan_defaults: {
        include_required: checked("rmIncludeRequired"),
        include_vae: checked("rmIncludeVae"),
        include_optional: checked("rmIncludeOptional"),
      },
      options: {
        max_plan_gb: num(val("rmMaxPlanGb")),
        workflow_download_enabled: checked("rmWorkflowEnabled"),
        catalog_auto_sync: checked("rmCatalogAutoSync"),
        tab_new_auto_download: checked("rmTabNewAuto"),
        tab_new_auto_download_require_base: checked("rmTabNewRequireBase"),
        tab_new_auto_download_followed_only: checked("rmTabNewFollowedOnly"),
        tab_new_auto_download_min_dwell_s: num(val("rmTabNewMinDwell")),
        tab_new_auto_close_downloaded: checked("rmTabNewAutoClose"),
      },
    };
  }

  function applySavedSettings(raw) {
    st.settings = raw;
    if (raw.options) st.options = Object.assign({}, st.options, raw.options);
    if (raw.policy) st.policy = raw.policy;
  }

  async function saveSettings() {
    let payload;
    try {
      payload = readSettingsForm();
    } catch (e) {
      st.settingsError = String((e && e.message) || e);
      renderSettings();
      return;
    }
    if (!payload) return;
    st.settingsBusy = true;
    st.settingsError = "";
    renderSettings();
    try {
      const raw = asJson(await api.call("related_save_settings", payload.policy,
        payload.plan_defaults, payload.options));
      if (!raw.ok) throw new Error(msgText(raw, "related.saveFailed", { msg: "" }));
      applySavedSettings(raw);
      st.settingsBusy = false;
      st.settingsOpen = false;
      renderSettings();
      toast(t("related.saved"));
      if (st.discover) runDiscover();
    } catch (e) {
      st.settingsBusy = false;
      st.settingsError = t("related.saveFailed", { msg: String((e && e.message) || e) });
      renderSettings();
    }
  }

  async function exportSettings() {
    try {
      const raw = asJson(await api.call("related_export_settings"));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      const area = document.querySelector("#rmPolicyIO");
      if (area) area.value = JSON.stringify(raw, null, 2);
      toast(t("related.exported"));
    } catch (e) {
      st.settingsError = t("related.importExportFailed", { msg: String((e && e.message) || e) });
      renderSettings();
    }
  }

  async function importSettings() {
    const area = document.querySelector("#rmPolicyIO");
    const text = area ? String(area.value || "").trim() : "";
    if (!text) {
      st.settingsError = t("related.importEmpty");
      renderSettings();
      return;
    }
    st.settingsBusy = true;
    st.settingsError = "";
    renderSettings();
    try {
      const raw = asJson(await api.call("related_import_settings", text));
      if (!raw.ok) throw new Error(msgText(raw, "related.importExportFailed", { msg: "" }));
      applySavedSettings(raw);
      st.settingsBusy = false;
      renderSettings();
      toast(t("related.imported"));
      if (st.discover) runDiscover();
    } catch (e) {
      st.settingsBusy = false;
      st.settingsError = t("related.importExportFailed", { msg: String((e && e.message) || e) });
      renderSettings();
    }
  }

  async function resetSettings() {
    st.settingsBusy = true;
    st.settingsError = "";
    renderSettings();
    try {
      const raw = asJson(await api.call("related_reset_settings"));
      if (!raw.ok) throw new Error(msgText(raw, "related.saveFailed", { msg: "" }));
      applySavedSettings(raw);
      st.settingsBusy = false;
      renderSettings();
      toast(t("related.resetDone"));
      if (st.discover) runDiscover();
    } catch (e) {
      st.settingsBusy = false;
      st.settingsError = t("related.saveFailed", { msg: String((e && e.message) || e) });
      renderSettings();
    }
  }

  async function loadBaseModels() {
    const btn = document.querySelector("#rmLoadBaseModels");
    if (btn) { btn.disabled = true; btn.textContent = t("related.loadingBaseModels"); }
    try {
      const raw = asJson(await api.call("related_base_models"));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      st.baseModels = list(raw.base_models);
      toast(t("related.baseModelsLoaded", { count: st.baseModels.length }));
    } catch (e) {
      st.settingsError = t("related.baseModelsFailed", { msg: String((e && e.message) || e) });
    }
    renderSettings();
  }

  function toggleChip(name) {
    const area = document.querySelector("#rmPolicyList");
    if (!area) return;
    const names = area.value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    const index = names.findIndex((x) => x.toLowerCase() === String(name).toLowerCase());
    if (index >= 0) names.splice(index, 1);
    else names.push(name);
    area.value = names.join("\n");
    const payload = readSettingsForm();
    if (payload && st.settings) {
      st.settings.policy = Object.assign({}, st.settings.policy, { list: payload.policy.list });
    }
    renderSettings();
  }

  // ---------------- 模型目录 ----------------

  function catalogRow(item) {
    const version = item.version || {};
    const decision = item.decision || {};
    const status = item.status || "new";
    const base = version.base_model || "";
    const tags = [];
    if (item.is_new) tags.push(badge(t("catalog.new"), "new"));
    if (item.type) tags.push(badge(item.type, "type"));
    if (item.type && String(item.type).toLowerCase() === "workflows") tags.push(badge(t("catalog.workflow"), "type"));
    if (base) tags.push(badge(base, status === "skipped_policy" ? "warn" : "base"));
    if (item.local) tags.push(badge(t("related.local"), "local"));
    const sources = list(item.sources).slice(0, 2).map((s) =>
      sourceLabel(s.source_kind) + (s.source_name ? " · " + s.source_name : "")).join(" / ");
    const sub = [];
    if (version.name) sub.push(version.name);
    if (version.size_kb) sub.push(fmtSizeKb(version.size_kb));
    if (item.creator) sub.push(item.creator);
    if (item.last_seen) sub.push(t("catalog.updated", { time: fmtClock(item.last_seen) }));
    const actions = [];
    if (status === "eligible" || status === "update_available" || status === "new") {
      actions.push('<button class="btn btn-tiny btn-primary" type="button" data-cat-enqueue="' +
        esc(item.model_id) + '">' + esc(t("catalog.action.enqueue")) + "</button>");
    }
    if (status === "wanted_later" || status === "ignored") {
      actions.push('<button class="btn btn-tiny" type="button" data-cat-decide="new" data-cat-model="' +
        esc(item.model_id) + '" data-cat-version="' + esc(version.version_id || "") + '">' +
        esc(t("catalog.action.restore")) + "</button>");
    } else {
      actions.push('<button class="btn btn-tiny" type="button" data-cat-decide="wanted_later" data-cat-model="' +
        esc(item.model_id) + '" data-cat-version="' + esc(version.version_id || "") + '">' +
        esc(t("catalog.action.wanted")) + "</button>");
      if (status !== "queued" && status !== "local" && status !== "downloaded") {
        actions.push('<button class="btn btn-tiny" type="button" data-cat-decide="ignored" data-cat-model="' +
          esc(item.model_id) + '" data-cat-version="' + esc(version.version_id || "") + '">' +
          esc(t("catalog.action.ignore")) + "</button>");
      }
    }
    actions.push('<button class="btn btn-tiny" type="button" data-cat-alt="' + esc(item.model_id) + '">' +
      esc(t("catalog.action.alternatives")) + "</button>");
    actions.push('<button class="icon-btn" type="button" data-cat-delete="' + esc(item.model_id) +
      '" aria-label="' + esc(t("catalog.action.delete")) + '" title="' + esc(t("catalog.action.delete")) + '">' +
      icon("trash") + "</button>");
    return '<article class="rm-cat-row" data-cat-row="' + esc(item.model_id) + '">' +
      '<div class="rm-cat-main">' +
        '<div class="rm-cat-name" title="' + esc(item.name || "") + '">' + esc(item.name || "—") + "</div>" +
        '<div class="rm-cat-sub">' + esc(sub.join(" · ")) + "</div>" +
        '<div class="rm-cat-tags">' + tags.join("") +
          (sources ? '<span class="rm-cat-source">' + esc(t("catalog.discoveredFrom", { name: sources })) + "</span>" : "") +
        "</div>" +
        (item.local_path ? '<div class="rm-cat-path" title="' + esc(item.local_path) + '">' +
          esc(t("catalog.localPath", { path: item.local_path })) + "</div>" : "") +
      "</div>" +
      '<div class="rm-cat-status ' + statusClass({ status: status, reason: decision.reason }) + '">' +
        esc(statusText({ status: status, reason: decision.reason })) + "</div>" +
      '<div class="rm-cat-actions">' + actions.join("") +
        (item.url ? '<button class="icon-btn" type="button" data-rm-open="' + esc(item.url) +
          '" aria-label="' + esc(t("catalog.action.open")) + '" title="' + esc(t("catalog.action.open")) + '">' +
          icon("external") + "</button>" : "") +
      "</div></article>";
  }

  function followChip(f) {
    const failed = !!f.last_error;
    const fresh = num(f.last_new_count);
    const title = failed ? t("catalog.followFailed", { msg: f.last_error })
      : (f.last_synced_at ? t("catalog.followSynced", { time: fmtClock(f.last_synced_at) }) : t("catalog.followNever"));
    return '<span class="rm-follow-chip' + (failed ? " error" : "") + '" title="' + esc(title) + '">' +
      badge(kindLabel(f.kind), "kind") + esc(f.name || f.ref_id || "") +
      (failed ? badge(t("catalog.followError"), "warn") : "") +
      (fresh ? badge(t("catalog.followNew", { count: fresh }), "new") : "") +
      '<button class="icon-btn" type="button" data-cat-unfollow="' + esc(f.kind) + '" data-cat-unfollow-ref="' +
      esc(f.ref_id) + '" aria-label="' + esc(t("related.unfollow")) + '" title="' + esc(t("related.unfollow")) + '">' +
      icon("x") + "</button></span>";
  }

  function renderCatalog() {
    const page = document.getElementById("page-catalog");
    if (!page) return;
    const c = st.catalog;
    const statsEl = document.getElementById("catStats");
    const followsEl = document.getElementById("catFollows");
    const listEl = document.getElementById("catList");
    const pagerEl = document.getElementById("catPager");
    if (!statsEl || !followsEl || !listEl) return;
    const by = (c.stats || {}).by_status || {};
    const allowed = num(by.eligible) + num(by.update_available);
    statsEl.innerHTML =
      '<span class="rm-stat">' + esc(t("catalog.stats", {
        total: num((c.stats || {}).total), allowed: allowed,
        wanted: num(by.wanted_later), ignored: num(by.ignored),
      })) + "</span>" +
      (num((c.stats || {}).new_count) ? '<span class="rm-stat">' +
        esc(t("catalog.newCount", { count: num((c.stats || {}).new_count) })) + "</span>" : "") +
      (num((c.stats || {}).follows_failed) ? '<span class="rm-stat warn">' +
        esc(t("catalog.followsFailedCount", { count: num((c.stats || {}).follows_failed) })) + "</span>" : "");
    const syncBtn = document.getElementById("catSync");
    if (syncBtn) {
      syncBtn.disabled = c.busy;
      const label = syncBtn.querySelector("span");
      if (label) label.textContent = c.busy && c.busyKind === "sync" ? t("catalog.syncing") : t("catalog.sync");
    }
    const reevalBtn = document.getElementById("catReeval");
    if (reevalBtn) {
      reevalBtn.disabled = c.busy;
      const label = reevalBtn.querySelector("span");
      if (label) label.textContent = c.busy && c.busyKind === "reeval" ? t("catalog.reevaluating") : t("catalog.reevaluate");
    }
    const follows = list(c.follows);
    followsEl.innerHTML = '<div class="rm-follows-head">' + esc(t("catalog.follows")) + "</div>" +
      (follows.length ? '<div class="rm-follows-list">' + follows.map(followChip).join("") + "</div>"
        : '<div class="rm-note">' + esc(t("catalog.followsEmpty")) + "</div>");
    if (c.error) {
      listEl.innerHTML = '<div class="rm-empty error">' + esc(c.error) + "</div>";
      if (pagerEl) pagerEl.innerHTML = "";
      return;
    }
    if (c.loading && !c.loaded) {
      listEl.innerHTML = '<div class="rm-empty">' + esc(t("catalog.loading")) + "</div>";
      if (pagerEl) pagerEl.innerHTML = "";
      return;
    }
    const rows = list(c.items);
    if (!rows.length) {
      listEl.innerHTML = '<div class="rm-empty">' + esc(c.loaded ? t("catalog.empty") : t("catalog.loading")) + "</div>";
      if (pagerEl) pagerEl.innerHTML = "";
      return;
    }
    listEl.innerHTML = rows.map(catalogRow).join("");
    if (pagerEl) {
      const pages = Math.max(1, num(c.pages));
      pagerEl.innerHTML = '<button class="btn btn-tiny" type="button" data-cat-page="' + (num(c.page) - 1) +
        '"' + (num(c.page) <= 1 ? " disabled" : "") + ">" + esc(t("catalog.prevPage")) + "</button>" +
        '<span class="rm-pager-info">' + esc(t("catalog.pageInfo", { page: num(c.page), pages: pages, total: num(c.total) })) + "</span>" +
        '<button class="btn btn-tiny" type="button" data-cat-page="' + (num(c.page) + 1) +
        '"' + (num(c.page) >= pages ? " disabled" : "") + ">" + esc(t("catalog.nextPage")) + "</button>";
    }
  }

  function maybeAutoSync() {
    const c = st.catalog;
    if (!st.options.catalog_auto_sync || c.autoSynced) return;
    const follows = list(c.follows);
    if (!follows.length) return;
    if (typeof hasCivitaiKey === "function" && !hasCivitaiKey()) return;
    const now = Date.now() / 1000;
    const stale = follows.some((f) => !num(f.last_synced_at) || now - num(f.last_synced_at) > 6 * 3600);
    if (!stale) return;
    c.autoSynced = true;
    syncFollows();
  }

  async function loadCatalog(page) {
    const c = st.catalog;
    if (page) c.page = Math.max(1, num(page));
    c.loading = true;
    c.error = "";
    renderCatalog();
    try {
      const raw = asJson(await api.call("catalog_search", c.query, {
        status: c.status, base_model: c.base, source: c.source,
        page: c.page, page_size: c.pageSize,
      }));
      if (!raw.ok) throw new Error(msgText(raw, "catalog.loadFailed", { msg: "" }));
      c.items = list(raw.items);
      c.total = num(raw.total);
      c.page = num(raw.page) || 1;
      c.pages = num(raw.pages) || 1;
      c.stats = raw.stats || {};
      c.follows = list(raw.follows);
      c.loaded = true;
      st.follows = c.follows;
    } catch (e) {
      c.error = t("catalog.loadFailed", { msg: String((e && e.message) || e) });
    }
    c.loading = false;
    renderCatalog();
    refreshCatalogFilters();
    maybeAutoSync();
  }

  function reloadCatalogFromFirstPage() {
    st.catalog.page = 1;
    loadCatalog(1);
  }

  async function catalogDecide(button) {
    const modelId = button.dataset.catModel;
    const versionId = button.dataset.catVersion || "";
    const status = button.dataset.catDecide;
    try {
      const raw = asJson(await api.call("catalog_decide", modelId, versionId, status, ""));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      toast(t("catalog.decided"));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.decideFailed", { msg: String((e && e.message) || e) }));
    }
  }

  async function submitEnqueue(items, confirm, retry) {
    try {
      const options = { max_gb: num(st.options.max_plan_gb), confirm: !!confirm, start: st.startNow };
      const raw = asJson(await api.call("related_enqueue", items, options));
      if (raw.needs_confirm) {
        st.confirm = { total_kb: num(raw.total_kb), max_gb: num(raw.max_gb), retry: retry };
        renderConfirm();
        return null;
      }
      if (!raw.ok && !raw.added) throw new Error(msgText(raw, "related.enqueueFailedMsg", { msg: "" }));
      const parts = [t("related.enqueueDone", { added: num(raw.added) })];
      if (num(raw.skipped)) parts.push(t("related.enqueueSkipped", { count: num(raw.skipped) }));
      if (num(raw.failed)) parts.push(t("related.enqueueFailed", { count: num(raw.failed) }));
      if (raw.started === false && num(raw.added)) parts.push(t("related.enqueuePaused"));
      toast(parts.join(" · "));
      return raw;
    } catch (e) {
      toast(t("related.enqueueFailedMsg", { msg: String((e && e.message) || e) }));
      return null;
    }
  }

  async function catalogEnqueue(modelId) {
    const item = list(st.catalog.items).find((x) => String(x.model_id) === String(modelId));
    if (!item) return;
    const version = item.version || {};
    const payload = [{
      model_id: item.model_id, version_id: version.version_id || "",
      file_id: version.file_id || "", size_kb: num(version.size_kb),
      source_kind: "catalog", source_ref: "", source_name: item.name || "", reason: "catalog",
    }];
    const raw = await submitEnqueue(payload, false, () => submitEnqueue(payload, true, null).then((r) => { if (r) loadCatalog(); }));
    if (raw) await loadCatalog();
  }

  async function syncFollows() {
    const c = st.catalog;
    if (!list(c.follows).length) {
      toast(t("catalog.syncNone"));
      return;
    }
    c.busy = true;
    c.busyKind = "sync";
    renderCatalog();
    try {
      const raw = asJson(await api.call("catalog_sync_follows"));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      const parts = [t("catalog.syncDone", { synced: num(raw.synced), count: num(raw.total_new) })];
      if (num(raw.failed)) parts.push(t("catalog.syncFailedCount", { count: num(raw.failed) }));
      toast(parts.join(" · "));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.syncFailed", { msg: String((e && e.message) || e) }));
    }
    c.busy = false;
    renderCatalog();
  }

  async function reevaluate() {
    const c = st.catalog;
    c.busy = true;
    c.busyKind = "reeval";
    renderCatalog();
    try {
      const raw = asJson(await api.call("catalog_reevaluate"));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      toast(t("catalog.reevaluateDone", { count: num(raw.total) }));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.reevaluateFailed", { msg: String((e && e.message) || e) }));
    }
    c.busy = false;
    renderCatalog();
  }

  async function catalogDelete(modelId) {
    try {
      const raw = asJson(await api.call("catalog_cleanup", 0, true, false, [modelId]));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      toast(msgText(raw, "catalog.cleaned"));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.cleanupFailed", { msg: String((e && e.message) || e) }));
    }
  }

  async function catalogCleanup() {
    try {
      const raw = asJson(await api.call("catalog_cleanup", 180, true, false, null));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      toast(msgText(raw, "catalog.cleaned"));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.cleanupFailed", { msg: String((e && e.message) || e) }));
    }
  }

  async function catalogMarkSeen() {
    try {
      const raw = asJson(await api.call("catalog_mark_seen"));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      toast(t("catalog.markedSeen", { count: num(raw.cleared) }));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.markSeenFailed", { msg: String((e && e.message) || e) }));
    }
  }

  function tabPendingRow(item) {
    const ev = item.eval || {};
    const mid = String(item.model_id || "");
    const checked = st.tabPending.selected.has(mid);
    const tags = [];
    if (ev.type) tags.push(badge(ev.type, "type"));
    if (ev.base_model) tags.push(badge(ev.base_model, "base"));
    if (ev.downloaded || ev.status === "local") tags.push(badge(t("tabPending.downloaded"), "local"));
    else if (ev.status === "skipped_paid" || ev.reason === "paid") {
      const deadline = Number(ev.paid_deadline) || 0;
      if (ev.paid_kind === "early_access" && deadline > Date.now() / 1000) {
        const days = Math.max(1, Math.ceil((deadline - Date.now() / 1000) / 86400));
        tags.push(badge(t("tabPending.paidUnlock", { days: days }), "warn"));
      } else if (ev.paid_kind === "paid_permanent") {
        tags.push(badge(t("tabPending.paidPermanent"), "warn"));
      } else if (ev.paid_kind === "unavailable") {
        tags.push(badge(t("tabPending.unavailable"), "warn"));
      } else {
        tags.push(badge(t("tabPending.paid"), "warn"));
      }
    }
    else if (ev.status === "not_found") tags.push(badge(t("tabPending.notFound"), "warn"));
    else if (ev.status === "eligible") tags.push(badge(t("tabPending.ready"), "ok"));
    else if (!ev.status) tags.push(badge(t("tabPending.evaluating"), "muted"));
    const sub = [];
    if (ev.name) sub.push(ev.name);
    if (ev.version_name) sub.push(ev.version_name);
    if (ev.size_kb) sub.push(fmtSizeKb(ev.size_kb));
    if (ev.creator) sub.push(ev.creator);
    if (item.first_seen) sub.push(t("tabPending.seenAt", { time: fmtClock(item.first_seen) }));
    const disabled = !!ev.status && ev.status !== "eligible" && ev.status !== "local";
    return '<div class="rm-pending-row' + (disabled ? " disabled" : "") + '" data-tab-pending-row="' + esc(mid) + '">' +
      '<input type="checkbox" data-tab-pending-check="' + esc(mid) + '"' + (checked ? " checked" : "") +
        (disabled ? " disabled" : "") + ' aria-label="' + esc(ev.name || item.title || mid) + '"/>' +
      '<span class="rm-pending-main" data-tab-pending-toggle="' + esc(mid) + '">' +
        '<span class="rm-pending-name" title="' + esc(item.title || ev.name || "") + '">' +
          esc(ev.name || item.title || mid) + "</span>" +
        '<span class="rm-pending-sub">' + esc(sub.join(" · ")) + "</span>" +
        '<span class="rm-pending-tags">' + tags.join("") + "</span>" +
      "</span>" +
      (item.url ? '<button class="icon-btn" type="button" data-rm-open="' + esc(item.url) +
        '" aria-label="' + esc(t("catalog.action.open")) + '" title="' + esc(t("catalog.action.open")) + '">' +
        icon("external") + "</button>" : "") +
      "</div>";
  }

  function renderTabPending() {
    const p = st.tabPending;
    const listEl = document.getElementById("tabPendingList");
    if (!listEl) return;
    const items = list(p.items);
    const dlBtn = document.getElementById("tabPendingDownload");
    const igBtn = document.getElementById("tabPendingIgnore");
    const clrBtn = document.getElementById("tabPendingClear");
    const refBtn = document.getElementById("tabPendingRefresh");
    if (dlBtn) dlBtn.disabled = p.busy || !p.selected.size;
    if (igBtn) igBtn.disabled = p.busy || !p.selected.size;
    if (clrBtn) clrBtn.disabled = p.busy || !items.length;
    if (refBtn) refBtn.disabled = p.busy || p.loading;
    if (p.error) {
      listEl.innerHTML = '<div class="rm-empty error">' + esc(p.error) + "</div>";
      return;
    }
    if (p.loading && !p.loaded) {
      listEl.innerHTML = '<div class="rm-empty">' + esc(t("tabPending.loading")) + "</div>";
      return;
    }
    if (!items.length) {
      listEl.innerHTML = '<div class="rm-empty">' + esc(t("tabPending.empty")) + "</div>";
      return;
    }
    listEl.innerHTML = '<div class="rm-pending-head">' + esc(t("tabPending.count", { count: items.length })) +
      (p.unevaluated ? " · " + esc(t("tabPending.unevaluated", { count: p.unevaluated })) : "") + "</div>" +
      items.map(tabPendingRow).join("");
  }

  async function loadTabPending(refresh) {
    const p = st.tabPending;
    if (p.loading || p.busy) return;
    p.loading = true;
    p.error = "";
    renderTabPending();
    try {
      const raw = asJson(await api.call("tab_pending_list", !!refresh, 20));
      if (!raw.ok) throw new Error(msgText(raw, "tabPending.loadFailed", { msg: "" }));
      p.items = list(raw.items);
      p.counts = raw.counts || {};
      p.unevaluated = num(raw.unevaluated);
      p.loaded = true;
      const ids = new Set(p.items.map((x) => String(x.model_id)));
      p.selected = new Set(Array.from(p.selected).filter((id) => ids.has(id)));
    } catch (e) {
      p.error = t("tabPending.loadFailed", { msg: String((e && e.message) || e) });
    }
    p.loading = false;
    renderTabPending();
    if (p.unevaluated > 0 && !refresh) setTimeout(() => loadTabPending(false), 50);
  }

  async function tabPendingDownload() {
    const p = st.tabPending;
    const ids = Array.from(p.selected);
    if (!ids.length || p.busy) return;
    p.busy = true;
    renderTabPending();
    try {
      const raw = asJson(await api.call("tab_pending_download", ids));
      if (!raw.ok && !num(raw.added) && !num(raw.skipped)) {
        throw new Error(msgText(raw, "tabPending.downloadFailed", { msg: "" }));
      }
      const parts = [t("related.enqueueDone", { added: num(raw.added) })];
      if (num(raw.skipped)) parts.push(t("related.enqueueSkipped", { count: num(raw.skipped) }));
      if (num(raw.failed)) parts.push(t("related.enqueueFailed", { count: num(raw.failed) }));
      toast(parts.join(" · "));
      p.selected.clear();
      p.busy = false;
      await loadTabPending(true);
    } catch (e) {
      toast(t("tabPending.downloadFailed", { msg: String((e && e.message) || e) }));
    }
    p.busy = false;
    renderTabPending();
  }

  async function tabPendingIgnore() {
    const p = st.tabPending;
    const ids = Array.from(p.selected);
    if (!ids.length || p.busy) return;
    p.busy = true;
    renderTabPending();
    try {
      const raw = asJson(await api.call("tab_pending_ignore", ids));
      if (!raw.ok) throw new Error(msgText(raw, "tabPending.ignoreFailed", { msg: "" }));
      toast(t("tabPending.ignored", { count: num(raw.changed) }));
      p.selected.clear();
      p.busy = false;
      await loadTabPending(true);
    } catch (e) {
      toast(t("tabPending.ignoreFailed", { msg: String((e && e.message) || e) }));
    }
    p.busy = false;
    renderTabPending();
  }

  async function tabPendingClear() {
    const p = st.tabPending;
    if (p.busy) return;
    p.busy = true;
    renderTabPending();
    try {
      const raw = asJson(await api.call("tab_pending_clear"));
      if (!raw.ok) throw new Error(msgText(raw, "tabPending.ignoreFailed", { msg: "" }));
      toast(t("tabPending.ignored", { count: num(raw.changed) }));
      p.selected.clear();
      p.busy = false;
      await loadTabPending(true);
    } catch (e) {
      toast(t("tabPending.ignoreFailed", { msg: String((e && e.message) || e) }));
    }
    p.busy = false;
    renderTabPending();
  }

  function bindTabPending() {
    const card = document.getElementById("tabPendingCard");
    if (!card) return;
    const refBtn = document.getElementById("tabPendingRefresh");
    if (refBtn) refBtn.addEventListener("click", () => loadTabPending(true));
    const dlBtn = document.getElementById("tabPendingDownload");
    if (dlBtn) dlBtn.addEventListener("click", tabPendingDownload);
    const igBtn = document.getElementById("tabPendingIgnore");
    if (igBtn) igBtn.addEventListener("click", tabPendingIgnore);
    const clrBtn = document.getElementById("tabPendingClear");
    if (clrBtn) clrBtn.addEventListener("click", tabPendingClear);
    card.addEventListener("change", (e) => {
      const cb = e.target.closest("[data-tab-pending-check]");
      if (!cb) return;
      const id = cb.dataset.tabPendingCheck;
      if (cb.checked) st.tabPending.selected.add(id);
      else st.tabPending.selected.delete(id);
      renderTabPending();
    });
    card.addEventListener("click", (e) => {
      const toggle = e.target.closest("[data-tab-pending-toggle]");
      if (!toggle) return;
      const id = toggle.dataset.tabPendingToggle;
      const cb = card.querySelector('[data-tab-pending-check="' + id + '"]');
      if (!cb || cb.disabled) return;
      cb.checked = !cb.checked;
      if (cb.checked) st.tabPending.selected.add(id);
      else st.tabPending.selected.delete(id);
      renderTabPending();
    });
  }

  async function openAlternatives(modelId) {
    const c = st.catalog;
    c.altModel = modelId;
    c.altLoading = true;
    c.altError = "";
    c.alternatives = null;
    renderAlternatives();
    try {
      const raw = asJson(await api.call("catalog_alternatives", modelId));
      if (!raw.ok) throw new Error(msgText(raw, ""));
      c.alternatives = list(raw.items);
    } catch (e) {
      c.altError = t("catalog.alternativesFailed", { msg: String((e && e.message) || e) });
    }
    c.altLoading = false;
    renderAlternatives();
  }

  function renderAlternatives() {
    const c = st.catalog;
    const mask = document.getElementById("rmAltMask");
    if (!mask) return;
    const open = !!c.altModel;
    mask.hidden = !open;
    if (!open) return;
    let body = "";
    if (c.altLoading) body = '<div class="rm-empty">' + esc(t("catalog.alternativesLoading")) + "</div>";
    else if (c.altError) body = '<div class="rm-empty error">' + esc(c.altError) + "</div>";
    else if (!list(c.alternatives).length) body = '<div class="rm-empty">' + esc(t("catalog.alternativesEmpty")) + "</div>";
    else {
      body = '<div class="rm-items">' + list(c.alternatives).map((item) => {
        const sourceKey = item.source === "same_base" ? "catalog.altSource.same_base" : "catalog.altSource.author";
        const key = itemKey(item);
        const selectable = isSelectable(item);
        return '<div class="rm-item" data-rm-item="' + esc(key) + '">' +
          '<div class="rm-item-main"><div class="rm-item-name">' + esc(item.name || "—") + "</div>" +
          '<div class="rm-item-sub">' + esc([item.version_name, item.size_kb ? fmtSizeKb(item.size_kb) : ""].filter(Boolean).join(" · ")) + "</div></div>" +
          '<div class="rm-item-tags">' + badge(t(sourceKey), "kind") +
            (item.base_model ? badge(item.base_model, "base") : "") + "</div>" +
          '<div class="rm-item-status ' + statusClass(item) + '">' + esc(statusText(item)) + "</div>" +
          '<button class="btn btn-tiny" type="button" data-rm-alt-enqueue="' + esc(key) + '"' +
            (selectable ? "" : " disabled") + ">" + esc(t("catalog.action.enqueue")) + "</button>" +
          "</div>";
      }).join("") + "</div>";
    }
    mask.innerHTML = '<div class="rm-dialog" role="dialog" aria-modal="true" aria-labelledby="rmAltTitle">' +
      '<div class="rm-dialog-head"><h3 id="rmAltTitle">' + esc(t("catalog.alternativesTitle")) + "</h3>" +
        '<button class="icon-btn" type="button" data-rm-alt-close aria-label="' + esc(t("related.close")) + '">' +
        icon("x") + "</button></div>" +
      '<div class="rm-dialog-body"><p class="rm-field-hint">' + esc(t("catalog.alternativesHint")) + "</p>" +
        body + "</div></div>";
  }

  async function enqueueAlternative(key) {
    const item = list(st.catalog.alternatives).find((x) => itemKey(x) === key);
    if (!item) return;
    const payload = [{
      model_id: item.model_id, version_id: item.version_id, file_id: item.file_id || "",
      size_kb: num(item.size_kb),
      source_kind: "alternatives", source_ref: st.catalog.altModel || "",
      source_name: item.name || "", reason: "alternative",
    }];
    const raw = await submitEnqueue(payload, false, () => submitEnqueue(payload, true, null).then((r) => { if (r && st.catalog.loaded) loadCatalog(); }));
    if (raw && st.catalog.loaded) loadCatalog();
  }

  // ---------------- 事件绑定 ----------------

  function openPanel() {
    st.open = true;
    const input = document.getElementById("rmSeedUrl");
    if (input && !input.value.trim()) {
      const row = document.querySelector("#urlRows .url-row input");
      const value = row ? String(row.value || "").trim() : "";
      if (value) input.value = value;
    }
    renderPanel();
    if (input && input.value.trim() && !st.discover && !st.discovering) runDiscover();
    else if (input) input.focus();
  }

  function closePanel() {
    st.open = false;
    renderPanel();
  }

  function bindPanel() {
    const panel = document.getElementById("relatedPanel");
    if (!panel) return;
    const openBtn = document.getElementById("btnRelatedDiscover");
    if (openBtn) openBtn.addEventListener("click", () => (st.open ? closePanel() : openPanel()));
    const closeBtn = document.getElementById("rmClose");
    if (closeBtn) closeBtn.addEventListener("click", closePanel);
    const discoverBtn = document.getElementById("rmDiscover");
    if (discoverBtn) discoverBtn.addEventListener("click", runDiscover);
    const cancelBtn = document.getElementById("rmCancel");
    if (cancelBtn) cancelBtn.addEventListener("click", cancelDiscover);
    const settingsBtn = document.getElementById("rmSettingsBtn");
    if (settingsBtn) settingsBtn.addEventListener("click", openSettings);
    const seedInput = document.getElementById("rmSeedUrl");
    if (seedInput) seedInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); runDiscover(); }
    });
    panel.addEventListener("click", (e) => {
      const target = e.target.closest("[data-rm-toggle],[data-rm-selall],[data-rm-selnone],[data-rm-follow],[data-rm-open],#rmEnqueue");
      if (!target) return;
      if (target.id === "rmEnqueue") { enqueueChecked(false); return; }
      if (target.dataset.rmOpen) { api.call("open_url", target.dataset.rmOpen); return; }
      if (target.dataset.rmToggle) {
        const key = target.dataset.rmToggle;
        const group = st.groups.find((g) => g.key === key);
        if (!group) return;
        if (st.expanded.has(key)) st.expanded.delete(key);
        else { st.expanded.add(key); ensureGroup(group); }
        renderPanel();
        return;
      }
      if (target.dataset.rmSelall) { setGroupChecked(target.dataset.rmSelall, "all"); return; }
      if (target.dataset.rmSelnone) { setGroupChecked(target.dataset.rmSelnone, "none"); return; }
      if (target.dataset.rmFollow) { toggleFollow(target); return; }
    });
    panel.addEventListener("change", (e) => {
      const versionSel = e.target.closest("[data-rm-version]");
      if (versionSel) { switchVersion(versionSel); return; }
      if (e.target.id === "rmStartNow") { st.startNow = !!e.target.checked; return; }
      const box = e.target.closest("[data-rm-check]");
      if (!box) return;
      const key = box.dataset.rmCheck;
      st.touched.add(key);
      if (box.checked) st.checked.add(key);
      else st.checked.delete(key);
      renderPanel();
    });
  }

  function bindSettings() {
    let mask = settingsDialog();
    if (!mask) {
      mask = document.createElement("div");
      mask.id = "rmSettingsMask";
      mask.className = "rm-mask";
      mask.hidden = true;
      document.body.appendChild(mask);
    }
    mask.addEventListener("click", (e) => {
      if (e.target === mask) { closeSettings(); return; }
      if (e.target.closest("[data-rm-settings-close]")) { closeSettings(); return; }
      if (e.target.closest("#rmSettingsSave")) { saveSettings(); return; }
      if (e.target.closest("#rmSettingsReset")) { resetSettings(); return; }
      if (e.target.closest("#rmExportSettings")) { exportSettings(); return; }
      if (e.target.closest("#rmImportSettings")) { importSettings(); return; }
      if (e.target.closest("#rmLoadBaseModels")) { loadBaseModels(); return; }
      const chip = e.target.closest("[data-rm-chip]");
      if (chip) toggleChip(chip.dataset.rmChip);
    });
    mask.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); closeSettings(); }
    });
  }

  function bindConfirm() {
    let mask = document.getElementById("rmConfirmMask");
    if (!mask) {
      mask = document.createElement("div");
      mask.id = "rmConfirmMask";
      mask.className = "rm-mask";
      mask.hidden = true;
      document.body.appendChild(mask);
    }
    mask.addEventListener("click", (e) => {
      if (e.target === mask || e.target.closest("#rmConfirmCancel")) {
        st.confirm = null;
        renderConfirm();
        return;
      }
      if (e.target.closest("#rmConfirmOk")) {
        const retry = st.confirm && st.confirm.retry;
        st.confirm = null;
        renderConfirm();
        if (typeof retry === "function") retry();
      }
    });
    mask.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); st.confirm = null; renderConfirm(); }
    });
  }

  function bindCatalog() {
    const page = document.getElementById("page-catalog");
    if (!page) return;
    const search = document.getElementById("catSearch");
    if (search) search.addEventListener("input", () => {
      st.catalog.query = search.value;
      clearTimeout(st.catalog.searchTimer);
      st.catalog.searchTimer = setTimeout(reloadCatalogFromFirstPage, 250);
    });
    const status = document.getElementById("catStatus");
    if (status) status.addEventListener("change", () => {
      st.catalog.status = status.value;
      reloadCatalogFromFirstPage();
    });
    const base = document.getElementById("catBase");
    if (base) base.addEventListener("change", () => {
      st.catalog.base = base.value;
      reloadCatalogFromFirstPage();
    });
    const source = document.getElementById("catSource");
    if (source) source.addEventListener("change", () => {
      st.catalog.source = source.value;
      reloadCatalogFromFirstPage();
    });
    const syncBtn = document.getElementById("catSync");
    if (syncBtn) syncBtn.addEventListener("click", syncFollows);
    const reevalBtn = document.getElementById("catReeval");
    if (reevalBtn) reevalBtn.addEventListener("click", reevaluate);
    const settingsBtn = document.getElementById("catSettings");
    if (settingsBtn) settingsBtn.addEventListener("click", openSettings);
    const markSeenBtn = document.getElementById("catMarkSeen");
    if (markSeenBtn) markSeenBtn.addEventListener("click", catalogMarkSeen);
    const cleanupBtn = document.getElementById("catCleanup");
    if (cleanupBtn) cleanupBtn.addEventListener("click", catalogCleanup);
    page.addEventListener("click", (e) => {
      const target = e.target.closest("[data-cat-enqueue],[data-cat-decide],[data-cat-alt],[data-cat-unfollow],[data-cat-delete],[data-cat-page],[data-rm-open]");
      if (!target) return;
      if (target.dataset.rmOpen) { api.call("open_url", target.dataset.rmOpen); return; }
      if (target.dataset.catEnqueue) { catalogEnqueue(target.dataset.catEnqueue); return; }
      if (target.dataset.catDecide) { catalogDecide(target); return; }
      if (target.dataset.catAlt) { openAlternatives(target.dataset.catAlt); return; }
      if (target.dataset.catDelete) { catalogDelete(target.dataset.catDelete); return; }
      if (target.dataset.catPage) { loadCatalog(num(target.dataset.catPage)); return; }
      if (target.dataset.catUnfollow) {
        api.call("catalog_unfollow", target.dataset.catUnfollow, target.dataset.catUnfollowRef)
          .then((raw) => { const r = asJson(raw); if (r.ok) { st.catalog.follows = list(r.follows); st.follows = st.catalog.follows; renderCatalog(); } })
          .catch(() => {});
      }
    });
  }

  function bindAlternatives() {
    let mask = document.getElementById("rmAltMask");
    if (!mask) {
      mask = document.createElement("div");
      mask.id = "rmAltMask";
      mask.className = "rm-mask";
      mask.hidden = true;
      document.body.appendChild(mask);
    }
    mask.addEventListener("click", (e) => {
      if (e.target === mask || e.target.closest("[data-rm-alt-close]")) {
        st.catalog.altModel = "";
        renderAlternatives();
        return;
      }
      const btn = e.target.closest("[data-rm-alt-enqueue]");
      if (btn) enqueueAlternative(btn.dataset.rmAltEnqueue);
    });
    mask.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); st.catalog.altModel = ""; renderAlternatives(); }
    });
  }

  function refreshCatalogFilters() {
    const c = st.catalog;
    const baseSel = document.getElementById("catBase");
    if (baseSel) {
      const current = baseSel.value;
      const bases = Array.from(new Set(list(c.items).map((x) => String((x.version || {}).base_model || "")).filter(Boolean))).sort();
      baseSel.innerHTML = '<option value="">' + esc(t("catalog.filter.base")) + "</option>" +
        bases.map((b) => '<option value="' + esc(b) + '"' + (b === current ? " selected" : "") + ">" + esc(b) + "</option>").join("");
      c.base = current;
    }
    const sourceSel = document.getElementById("catSource");
    if (sourceSel) {
      const current = sourceSel.value;
      const kinds = ["seed", "collection", "prefix", "tag", "author", "recommended", "image", "follow"];
      sourceSel.innerHTML = '<option value="">' + esc(t("catalog.filter.source")) + "</option>" +
        kinds.map((k) => '<option value="' + esc(k) + '"' + (k === current ? " selected" : "") + ">" + esc(sourceLabel(k)) + "</option>").join("");
      c.source = current;
    }
  }

  function refreshCatalogI18n() {
    const status = document.getElementById("catStatus");
    if (status) {
      const current = status.value;
      const opts = [
        ["", "catalog.filter.all"], ["new", "catalog.filter.new"], ["eligible", "catalog.filter.allowed"],
        ["update_available", "catalog.filter.update"], ["local", "catalog.filter.local"],
        ["skipped_policy", "catalog.filter.blocked"], ["wanted_later", "catalog.filter.wanted"],
        ["ignored", "catalog.filter.ignored"], ["queued", "catalog.filter.queued"],
        ["downloaded", "catalog.filter.downloaded"],
      ];
      status.innerHTML = opts.map(([v, k]) => '<option value="' + v + '"' + (v === current ? " selected" : "") + ">" + esc(t(k)) + "</option>").join("");
      st.catalog.status = current;
    }
    refreshCatalogFilters();
  }

  function onPageChanged(name) {
    if (name === "catalog") {
      refreshCatalogI18n();
      if (!st.catalog.loaded) loadCatalog();
      else { refreshCatalogFilters(); renderCatalog(); maybeAutoSync(); }
      if (!st.tabPending.loaded) loadTabPending(false);
      else renderTabPending();
    }
  }

  function loadOptions() {
    api.call("related_settings").then((raw) => {
      const r = asJson(raw);
      if (r.ok) {
        if (r.options) st.options = Object.assign({}, st.options, r.options);
        if (r.policy) st.policy = r.policy;
      }
    }).catch(() => {});
  }

  function init() {
    bindPanel();
    bindSettings();
    bindConfirm();
    bindCatalog();
    bindAlternatives();
    bindTabPending();
    refreshCatalogI18n();
    loadOptions();
    window.addEventListener("cft:page-changed", (e) => onPageChanged(e.detail && e.detail.page));
    window.addEventListener("cft:language-changed", () => {
      refreshCatalogI18n();
      renderPanel();
      renderCatalog();
      renderSettings();
      renderAlternatives();
      renderConfirm();
      renderTabPending();
    });
    if (window.CFTI18n) window.CFTI18n.refresh();
  }

  window.CftRelated = {
    open: openPanel,
    close: closePanel,
    discover: runDiscover,
    cancel: cancelDiscover,
    refresh: renderPanel,
    state: st,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
