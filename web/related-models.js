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

  const REASON_KEYS = {
    base_not_allowed: "related.reason.base_not_allowed",
    paid: "related.reason.paid",
    too_old: "related.reason.too_old",
    low_downloads: "related.reason.low_downloads",
    no_versions: "related.reason.no_versions",
    local: "related.reason.local",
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
    wanted_later: "related.reason.wanted_later",
    ignored: "related.reason.ignored",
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
    if (status === "local" || status === "update_available") return "local";
    if (status === "queued") return "queued";
    if (status === "ignored" || status === "wanted_later") return "muted";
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
    discover: null,
    error: "",
    groups: [],
    itemsByKey: new Map(),
    checked: new Set(),
    touched: new Set(),
    expanded: new Set(),
    enqueueing: false,
    message: "",
    follows: [],
    settings: null,
    settingsOpen: false,
    settingsBusy: false,
    settingsError: "",
    baseModels: [],
    catalog: {
      loaded: false, loading: false, items: [], stats: {}, follows: [],
      query: "", status: "", base: "", source: "", error: "", message: "",
      busy: false, alternatives: null, altLoading: false, altError: "", altModel: "",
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

  function badge(text, cls) {
    return '<span class="rm-badge ' + (cls || "") + '">' + esc(text) + "</span>";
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
    if (item.type && String(item.type).toLowerCase() === "workflows") tags.push(badge(t("related.workflow"), "type"));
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
    return '<div class="rm-items">' + group.items.map(itemRow).join("") + "</div>" +
      (group.note ? '<div class="rm-group-note">' + esc(group.note) + "</div>" : "");
  }

  function seedCard(model) {
    if (!model) return "";
    const base = model.base_model || "";
    const tags = [];
    if (model.type) tags.push(badge(model.type, "type"));
    if (base) tags.push(badge(base, model.status === "skipped_base" ? "warn" : "base"));
    if (model.creator) tags.push(badge(model.creator, "creator"));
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
    if (!st.open) return;
    rebuildIndex();
    status.textContent = st.message || "";
    status.className = "rm-status" + (st.error ? " error" : "");
    if (st.error) status.textContent = st.error;
    if (st.discovering) {
      body.innerHTML = '<div class="rm-empty">' + esc(t("related.discovering")) + "</div>";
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
      parts.push('<div class="rm-note">' + esc(note) + "</div>");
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
    parts.push('<div class="rm-footer">' +
      '<span class="rm-footer-info">' + esc(t("related.selectedCount", { count: summary.count })) +
        (summary.sizeKb ? " · " + esc(t("related.totalSize", { size: fmtSizeKb(summary.sizeKb) })) : "") +
      "</span>" +
      '<span class="rm-footer-hint">' + esc(t("related.planHint")) + "</span>" +
      '<button class="btn btn-primary" type="button" id="rmEnqueue"' +
        (st.enqueueing || !summary.count ? " disabled" : "") + ">" +
        icon("download") + "<span>" +
        esc(st.enqueueing ? t("related.enqueueing") : t("related.enqueue")) + "</span></button>" +
      "</div>");
    body.innerHTML = parts.join("");
  }

  // ---------------- 发现流程 ----------------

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
    renderPanel();
    try {
      const raw = asJson(await api.call("related_discover", url));
      if (!raw.ok) throw new Error(raw.msg || t("related.discoverFailed", { msg: "" }));
      st.discover = raw;
      st.groups = buildGroups(raw);
      for (const group of st.groups) {
        if (group.items) applyDefaults(group.items);
        if (group.open) st.expanded.add(group.key);
      }
      st.follows = list(raw.follows);
    } catch (e) {
      st.error = t("related.discoverFailed", { msg: String((e && e.message) || e) });
    }
    st.discovering = false;
    renderPanel();
  }

  async function ensureGroup(group) {
    if (!group || group.items || group.loading) return;
    group.loading = true;
    group.error = "";
    renderPanel();
    try {
      const raw = asJson(await api.call("related_group", group.kind, group.ref));
      if (!raw.ok) throw new Error(raw.msg || t("related.groupFailed"));
      group.items = list((raw.plan || {}).items);
      group.note = raw.note || "";
      if (raw.confidence) group.confidence = raw.confidence;
      applyDefaults(group.items);
    } catch (e) {
      group.error = String((e && e.message) || e);
    }
    group.loading = false;
    renderPanel();
  }

  async function enqueueChecked() {
    const items = [];
    for (const key of st.checked) {
      const item = st.itemsByKey.get(key);
      if (!item || !isSelectable(item)) continue;
      items.push({
        model_id: item.model_id, version_id: item.version_id, file_id: item.file_id || "",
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
      const raw = asJson(await api.call("related_enqueue", items));
      if (!raw.ok && !raw.added) throw new Error(raw.msg || t("related.enqueueFailedMsg", { msg: "" }));
      const parts = [t("related.enqueueDone", { added: num(raw.added) })];
      if (num(raw.skipped)) parts.push(t("related.enqueueSkipped", { count: num(raw.skipped) }));
      if (num(raw.failed)) parts.push(t("related.enqueueFailed", { count: num(raw.failed) }));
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
      if (!raw.ok) throw new Error(raw.msg || "");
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
    const mode = policy.mode || "allow";
    const pick = policy.version_pick || "newest_allowed_base";
    const listText = list(policy.list).join("\n");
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
        '<div class="rm-field"><label for="rmVersionPick">' + esc(t("related.versionPick")) + "</label>" +
          '<select class="input" id="rmVersionPick">' +
            ["newest_allowed_base", "latest_only_if_allowed"].map((v) => '<option value="' + v + '"' +
              (pick === v ? " selected" : "") + ">" + esc(t("related.versionPick." + v)) + "</option>").join("") +
          "</select></div>" +
        '<div class="rm-field-row">' +
          '<div class="rm-field"><label for="rmMaxAge">' + esc(t("related.maxAge")) + "</label>" +
            '<input class="input" id="rmMaxAge" type="number" min="0" step="1" value="' +
            esc(num(policy.max_age_months)) + '"/></div>' +
          '<div class="rm-field"><label for="rmMinDownloads">' + esc(t("related.minDownloads")) + "</label>" +
            '<input class="input" id="rmMinDownloads" type="number" min="0" step="100" value="' +
            esc(num(policy.min_downloads)) + '"/></div>' +
        "</div>" +
        '<label class="rm-check-row"><input type="checkbox" id="rmExcludeEarly"' +
          (policy.exclude_early_access !== false ? " checked" : "") + "/><span>" +
          esc(t("related.excludeEarlyAccess")) + "</span></label>" +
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
      "</div>" +
      '<div class="rm-dialog-actions">' +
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
      if (!raw.ok) throw new Error(raw.msg || "");
      st.settings = raw;
      st.baseModels = list(raw.base_models);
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
    return {
      policy: {
        mode: val("rmPolicyMode") || "allow",
        list: names,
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
    };
  }

  async function saveSettings() {
    const payload = readSettingsForm();
    if (!payload) return;
    st.settingsBusy = true;
    st.settingsError = "";
    renderSettings();
    try {
      const raw = asJson(await api.call("related_save_settings", payload.policy, payload.plan_defaults));
      if (!raw.ok) throw new Error(raw.msg || t("related.saveFailed", { msg: "" }));
      st.settings = raw;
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

  async function loadBaseModels() {
    const btn = document.querySelector("#rmLoadBaseModels");
    if (btn) { btn.disabled = true; btn.textContent = t("related.loadingBaseModels"); }
    try {
      const raw = asJson(await api.call("related_base_models"));
      if (!raw.ok) throw new Error(raw.msg || "");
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

  function catalogFiltered() {
    const c = st.catalog;
    const q = String(c.query || "").trim().toLowerCase();
    return list(c.items).filter((item) => {
      if (c.status && item.status !== c.status) return false;
      const base = String((item.version || {}).base_model || "");
      if (c.base && base !== c.base) return false;
      if (c.source) {
        const hay = list(item.sources).map((s) => (s.source_name || "") + " " + (s.source_kind || "")).join(" ").toLowerCase();
        if (!hay.includes(c.source.toLowerCase())) return false;
      }
      if (q) {
        const hay = [item.name, item.creator, list(item.tags).join(" ")].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function catalogRow(item) {
    const version = item.version || {};
    const decision = item.decision || {};
    const status = item.status || "new";
    const base = version.base_model || "";
    const tags = [];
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
      if (status !== "queued" && status !== "local") {
        actions.push('<button class="btn btn-tiny" type="button" data-cat-decide="ignored" data-cat-model="' +
          esc(item.model_id) + '" data-cat-version="' + esc(version.version_id || "") + '">' +
          esc(t("catalog.action.ignore")) + "</button>");
      }
    }
    actions.push('<button class="btn btn-tiny" type="button" data-cat-alt="' + esc(item.model_id) + '">' +
      esc(t("catalog.action.alternatives")) + "</button>");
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

  function renderCatalog() {
    const page = document.getElementById("page-catalog");
    if (!page) return;
    const c = st.catalog;
    const statsEl = document.getElementById("catStats");
    const followsEl = document.getElementById("catFollows");
    const listEl = document.getElementById("catList");
    if (!statsEl || !followsEl || !listEl) return;
    const by = (c.stats || {}).by_status || {};
    const allowed = num(by.eligible) + num(by.update_available);
    statsEl.innerHTML =
      '<span class="rm-stat">' + esc(t("catalog.stats", {
        total: num((c.stats || {}).total), allowed: allowed,
        wanted: num(by.wanted_later), ignored: num(by.ignored),
      })) + "</span>";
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
      (follows.length ? '<div class="rm-follows-list">' + follows.map((f) =>
        '<span class="rm-follow-chip">' + badge(kindLabel(f.kind), "kind") + esc(f.name || f.ref_id || "") +
        '<button class="icon-btn" type="button" data-cat-unfollow="' + esc(f.kind) + '" data-cat-unfollow-ref="' +
        esc(f.ref_id) + '" aria-label="' + esc(t("related.unfollow")) + '" title="' + esc(t("related.unfollow")) + '">' +
        icon("x") + "</button></span>").join("") + "</div>"
        : '<div class="rm-note">' + esc(t("catalog.followsEmpty")) + "</div>");
    if (c.error) {
      listEl.innerHTML = '<div class="rm-empty error">' + esc(c.error) + "</div>";
      return;
    }
    if (c.loading && !c.loaded) {
      listEl.innerHTML = '<div class="rm-empty">' + esc(t("catalog.loading")) + "</div>";
      return;
    }
    const rows = catalogFiltered();
    if (!rows.length) {
      listEl.innerHTML = '<div class="rm-empty">' + esc(c.loaded ? t("catalog.empty") : t("catalog.loading")) + "</div>";
      return;
    }
    listEl.innerHTML = rows.map(catalogRow).join("");
  }

  async function loadCatalog() {
    const c = st.catalog;
    c.loading = true;
    c.error = "";
    renderCatalog();
    try {
      const raw = asJson(await api.call("catalog_search", "", { limit: 500 }));
      if (!raw.ok) throw new Error(raw.msg || "");
      c.items = list(raw.items);
      c.stats = raw.stats || {};
      c.follows = list(raw.follows);
      c.loaded = true;
      st.follows = c.follows;
    } catch (e) {
      c.error = t("catalog.loadFailed", { msg: String((e && e.message) || e) });
    }
    c.loading = false;
    renderCatalog();
  }

  async function catalogDecide(button) {
    const modelId = button.dataset.catModel;
    const versionId = button.dataset.catVersion || "";
    const status = button.dataset.catDecide;
    try {
      const raw = asJson(await api.call("catalog_decide", modelId, versionId, status, ""));
      if (!raw.ok) throw new Error(raw.msg || "");
      toast(t("catalog.decided"));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.decideFailed", { msg: String((e && e.message) || e) }));
    }
  }

  async function catalogEnqueue(modelId) {
    const item = list(st.catalog.items).find((x) => String(x.model_id) === String(modelId));
    if (!item) return;
    const version = item.version || {};
    const payload = [{
      model_id: item.model_id, version_id: version.version_id || "",
      file_id: version.file_id || "", source_kind: "catalog", source_ref: "",
      source_name: item.name || "", reason: "catalog",
    }];
    try {
      const raw = asJson(await api.call("related_enqueue", payload));
      if (!raw.ok && !raw.added) throw new Error(raw.msg || "");
      const parts = [t("related.enqueueDone", { added: num(raw.added) })];
      if (num(raw.skipped)) parts.push(t("related.enqueueSkipped", { count: num(raw.skipped) }));
      if (num(raw.failed)) parts.push(t("related.enqueueFailed", { count: num(raw.failed) }));
      toast(parts.join(" · "));
      await loadCatalog();
    } catch (e) {
      toast(t("related.enqueueFailedMsg", { msg: String((e && e.message) || e) }));
    }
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
      if (!raw.ok) throw new Error(raw.msg || "");
      toast(t("catalog.syncDone", { synced: num(raw.synced), count: num(raw.total_new) }));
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
      if (!raw.ok) throw new Error(raw.msg || "");
      toast(t("catalog.reevaluateDone", { count: num(raw.total) }));
      await loadCatalog();
    } catch (e) {
      toast(t("catalog.reevaluateFailed", { msg: String((e && e.message) || e) }));
    }
    c.busy = false;
    renderCatalog();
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
      if (!raw.ok) throw new Error(raw.msg || "");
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
      source_kind: "alternatives", source_ref: st.catalog.altModel || "",
      source_name: item.name || "", reason: "alternative",
    }];
    try {
      const raw = asJson(await api.call("related_enqueue", payload));
      if (!raw.ok && !raw.added) throw new Error(raw.msg || "");
      const parts = [t("related.enqueueDone", { added: num(raw.added) })];
      if (num(raw.skipped)) parts.push(t("related.enqueueSkipped", { count: num(raw.skipped) }));
      if (num(raw.failed)) parts.push(t("related.enqueueFailed", { count: num(raw.failed) }));
      toast(parts.join(" · "));
      if (st.catalog.loaded) loadCatalog();
    } catch (e) {
      toast(t("related.enqueueFailedMsg", { msg: String((e && e.message) || e) }));
    }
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
    const settingsBtn = document.getElementById("rmSettingsBtn");
    if (settingsBtn) settingsBtn.addEventListener("click", openSettings);
    const seedInput = document.getElementById("rmSeedUrl");
    if (seedInput) seedInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); runDiscover(); }
    });
    panel.addEventListener("click", (e) => {
      const target = e.target.closest("[data-rm-toggle],[data-rm-selall],[data-rm-selnone],[data-rm-follow],[data-rm-open],#rmEnqueue");
      if (!target) return;
      if (target.id === "rmEnqueue") { enqueueChecked(); return; }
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
      if (e.target.closest("#rmLoadBaseModels")) { loadBaseModels(); return; }
      const chip = e.target.closest("[data-rm-chip]");
      if (chip) toggleChip(chip.dataset.rmChip);
    });
    mask.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); closeSettings(); }
    });
  }

  function bindCatalog() {
    const page = document.getElementById("page-catalog");
    if (!page) return;
    const search = document.getElementById("catSearch");
    if (search) search.addEventListener("input", () => { st.catalog.query = search.value; renderCatalog(); });
    const status = document.getElementById("catStatus");
    if (status) status.addEventListener("change", () => { st.catalog.status = status.value; renderCatalog(); });
    const base = document.getElementById("catBase");
    if (base) base.addEventListener("change", () => { st.catalog.base = base.value; renderCatalog(); });
    const source = document.getElementById("catSource");
    if (source) source.addEventListener("change", () => { st.catalog.source = source.value; renderCatalog(); });
    const syncBtn = document.getElementById("catSync");
    if (syncBtn) syncBtn.addEventListener("click", syncFollows);
    const reevalBtn = document.getElementById("catReeval");
    if (reevalBtn) reevalBtn.addEventListener("click", reevaluate);
    const settingsBtn = document.getElementById("catSettings");
    if (settingsBtn) settingsBtn.addEventListener("click", openSettings);
    page.addEventListener("click", (e) => {
      const target = e.target.closest("[data-cat-enqueue],[data-cat-decide],[data-cat-alt],[data-cat-unfollow],[data-rm-open]");
      if (!target) return;
      if (target.dataset.rmOpen) { api.call("open_url", target.dataset.rmOpen); return; }
      if (target.dataset.catEnqueue) { catalogEnqueue(target.dataset.catEnqueue); return; }
      if (target.dataset.catDecide) { catalogDecide(target); return; }
      if (target.dataset.catAlt) { openAlternatives(target.dataset.catAlt); return; }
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
        ["", "catalog.filter.all"], ["eligible", "catalog.filter.allowed"],
        ["update_available", "catalog.filter.update"], ["local", "catalog.filter.local"],
        ["skipped_policy", "catalog.filter.blocked"], ["wanted_later", "catalog.filter.wanted"],
        ["ignored", "catalog.filter.ignored"], ["queued", "catalog.filter.queued"],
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
      else { refreshCatalogFilters(); renderCatalog(); }
    }
  }

  function init() {
    bindPanel();
    bindSettings();
    bindCatalog();
    bindAlternatives();
    refreshCatalogI18n();
    window.addEventListener("cft:page-changed", (e) => onPageChanged(e.detail && e.detail.page));
    window.addEventListener("cft:language-changed", () => {
      refreshCatalogI18n();
      renderPanel();
      renderCatalog();
      renderSettings();
      renderAlternatives();
    });
    if (window.CFTI18n) window.CFTI18n.refresh();
  }

  window.CftRelated = {
    open: openPanel,
    close: closePanel,
    discover: runDiscover,
    refresh: renderPanel,
    state: st,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
