/* 模型依赖面板：解析 → 本地命中 / 精确补齐 / 候选确认下载。
 * 所有在线下载都必须由用户点选版本与文件；文件名候选绝不自动下载。 */
(function () {
  "use strict";

  const escText = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const fmt = (kb) => {
    const n = Number(kb || 0) * 1024;
    if (!n) return "-";
    if (typeof window.fmtSize === "function") return window.fmtSize(n);
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = n;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : v) + " " + u[i];
  };
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const keyOf = (item) => {
    const m = item && item.match ? item.match : (item || {});
    return String(m.ref || m.name || m.path || "").toLowerCase();
  };
  const nsfwOn = (item) => !!item.nsfw;
  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function normalizeReport(report) {
    const refs = Array.isArray(report) ? report : (report && report.refs) || [];
    return refs.filter((r) => r && (r.ref || r.name)).map((r) => ({
      match: r,
      query: r.search_query || r.ref || r.name || "",
      nsfw: false,
      searchState: "idle",
      candidates: [],
      error: "",
      status: "",
      count: Number(r.count || 0),
      items: Array.isArray(r.items) ? r.items : [],
    }));
  }

  function mergeResolved(refs, payload) {
    const matches = Array.isArray(payload.items) ? payload.items : [];
    return (refs || []).map((raw, i) => {
      const name = typeof raw === "string" ? raw : (raw.name || raw.ref || raw.filename || "");
      const fallback = { ref: name, name, local: false, match: "candidate", search_query: name, ambiguous: false };
      const match = matches[i] || matches.find((m) => String(m.ref || "").toLowerCase() === String(name).toLowerCase()) || fallback;
      return {
        match,
        query: match.search_query || name,
        nsfw: false,
        searchState: "idle",
        candidates: [],
        error: "",
        status: "",
      };
    });
  }

  function statusOf(m) {
    if (m && m.ambiguous) return { label: "本地多份", cls: "warn" };
    if (m && m.local) return { label: "本地已有", cls: "ok" };
    if (m && m.match === "exact") return { label: "可精确补齐", cls: "exact" };
    return { label: "需要确认", cls: "miss" };
  }

  function summary(refs) {
    let local = 0, ambiguous = 0, missing = 0;
    for (const item of refs) {
      if (item.match && item.match.ambiguous) ambiguous++;
      else if (item.match && item.match.local) local++;
      else missing++;
    }
    return { local, ambiguous, missing };
  }

  function defaultSelection(item, modelIndex) {
    const models = item.candidates || [];
    const model = models[modelIndex] || models[0];
    if (!model) return null;
    const versions = Array.isArray(model.versions) ? model.versions : [];
    let versionIndex = 0;
    const refName = String((item.match && (item.match.name || item.match.ref)) || "").toLowerCase();
    const refStem = refName.replace(/\.[^.]+$/, "");
    for (let i = 0; i < versions.length; i++) {
      const files = versions[i].files || [];
      if (files.some((f) => {
        const n = String(f.name || "").toLowerCase();
        return n === refName || n.replace(/\.[^.]+$/, "") === refStem;
      })) { versionIndex = i; break; }
    }
    const version = versions[versionIndex];
    const files = (version && version.files) || [];
    const hit = files.find((f) => {
      const n = String(f.name || "").toLowerCase();
      return n === refName || n.replace(/\.[^.]+$/, "") === refStem;
    }) || files.find((f) => f.primary) || files[0];
    return {
      modelIndex,
      versionIndex,
      fileId: hit ? hit.id : null,
    };
  }

  function selectedFor(item, modelIndex) {
    item.selections = item.selections || {};
    const key = String(modelIndex);
    if (!item.selections[key]) item.selections[key] = defaultSelection(item, modelIndex);
    return item.selections[key];
  }

  function candidateHtml(item, itemIndex) {
    const m = item.match || {};
    if (item.searchState === "loading") return '<div class="dep-note">正在搜索 C 站…</div>';
    if (item.error) return '<div class="dep-error">' + escText(item.error) + '</div>';
    if (item.searchState !== "done") return "";
    const models = item.candidates || [];
    if (!models.length) return '<div class="dep-note">没有找到候选。可以改搜索词后重试；不会自动换词，也不会猜着下载。</div>';
    return '<div class="dep-cands">' + models.map((model, mi) => {
      const versions = Array.isArray(model.versions) ? model.versions : [];
      if (!versions.length) return "";
      const sel = selectedFor(item, mi);
      const version = versions[sel.versionIndex] || versions[0];
      const files = (version && version.files) || [];
      return '<article class="dep-cand" data-model-index="' + mi + '">' +
        '<div class="dep-cand-head"><strong>' + escText(model.name || "未命名模型") + '</strong>' +
        '<span class="dep-dim">' + escText([model.type, model.creator, model.nsfw ? "NSFW" : ""].filter(Boolean).join(" · ")) + '</span></div>' +
        '<div class="dep-cand-meta">' + escText((model.base_models || []).join(" / ") || "底模未知") +
        (model.stats && model.stats.downloads != null ? ' · ' + Number(model.stats.downloads).toLocaleString() + ' 次下载' : '') + '</div>' +
        '<div class="dep-cand-controls">' +
        '<label>版本<select class="input dep-version" data-key="' + itemIndex + '" data-model="' + mi + '">' +
        versions.map((v, vi) => '<option value="' + vi + '"' + (vi === sel.versionIndex ? ' selected' : '') + '>' +
          escText([v.name || ("#" + v.id), v.base_model, (v.published_at || "").slice(0, 10)].filter(Boolean).join(" · ")) + '</option>').join("") +
        '</select></label>' +
        '<label>文件<select class="input dep-file" data-key="' + itemIndex + '" data-model="' + mi + '" data-file-select="' + itemIndex + '-' + mi + '">' +
        (files.length ? files.map((f) => '<option value="' + escText(f.id) + '"' + (String(f.id) === String(sel.fileId) ? ' selected' : '') + '>' +
          escText((f.name || ("#" + f.id)) + " · " + fmt(f.size_kb) + (f.type ? " · " + f.type : "")) + '</option>').join("") :
          '<option value="">该版本没有可下载的权重文件</option>') +
        '</select></label>' +
        '<button class="btn btn-primary dep-download" data-key="' + itemIndex + '" data-model="' + mi + '"' + (files.length ? '' : ' disabled') + '>下载此文件</button>' +
        '</div></article>';
    }).join("") + '</div>';
  }

  function cardHtml(item, itemIndex) {
    const m = item.match || {};
    const st = statusOf(m);
    const isLocal = !!m.local;
    const ambiguousPaths = !!(m.ambiguous && Array.isArray(m.paths) && m.paths.length);
    const name = m.name || m.ref || "未命名引用";
    const ids = [];
    if (m.model_id) ids.push("模型 " + m.model_id);
    if (m.version_id) ids.push("版本 " + m.version_id);
    let actions = "";
    if (isLocal || ambiguousPaths) {
      actions += ambiguousPaths
        ? m.paths.map((p) => '<button class="btn dep-open-model" data-path="' + escText(p) + '">打开 ' + escText(p.split(/[\\/]/).pop() || p) + '</button>').join("")
        : '<button class="btn dep-open-model" data-path="' + escText(m.path || "") + '">打开模型</button>';
    }
    if (!(isLocal && !ambiguousPaths)) {
      if (m.match === "exact") {
        actions += '<button class="btn btn-primary dep-exact" data-key="' + itemIndex + '">补齐这个版本</button>';
      }
      actions += '<button class="btn dep-search" data-key="' + itemIndex + '">搜索候选</button>';
    }
    const samples = (item.items || []).length
      ? '<details class="dep-samples"><summary>涉及 ' + Number(item.count || item.items.length) + ' 个资源，展开样本</summary><ul>' +
        item.items.slice(0, 5).map((row) => '<li title="' + escText(row.path || "") + '">' + escText(row.filename || row.path || "") + '</li>').join("") +
        '</ul></details>'
      : "";
    const searchBox = (isLocal && !ambiguousPaths) ? "" :
      '<div class="dep-search-row">' +
      '<input class="input dep-query" data-key="' + itemIndex + '" value="' + escText(item.query || "") + '" placeholder="搜索 C 站模型名" aria-label="搜索 C 站候选"/>' +
      '<label class="dep-check"><input type="checkbox" class="dep-nsfw" data-key="' + itemIndex + '"' + (item.nsfw ? ' checked' : '') + '/>包含 NSFW</label>' +
      '<button class="btn dep-search-run" data-key="' + itemIndex + '">搜索</button></div>';
    return '<article class="dep-card" data-key="' + itemIndex + '">' +
      '<div class="dep-card-head"><div class="dep-title"><span class="dep-badge ' + st.cls + '">' + st.label + '</span>' +
      '<strong title="' + escText(name) + '">' + escText(name) + '</strong></div>' +
      '<span class="dep-dim">' + escText([m.type, m.base].filter(Boolean).join(" · ")) + '</span></div>' +
      (ids.length ? '<div class="dep-dim dep-ids">' + escText(ids.join(" · ")) + '</div>' : "") +
      (m.path ? '<div class="dep-path" title="' + escText(m.path) + '">' + escText(m.path) + '</div>' : "") +
      (m.ambiguous && m.paths ? '<div class="dep-note">本地命中多份，未替你选择；点上面的按钮打开确认。</div>' : "") +
      samples + searchBox + candidateHtml(item, itemIndex) +
      (item.status ? '<div class="dep-status">' + escText(item.status) + '</div>' : "") +
      (actions ? '<div class="dep-actions">' + actions + '</div>' : "") +
      '</article>';
  }

  function render() {
    const st = current;
    if (!st) return;
    const s = summary(st.refs || []);
    const report = st.report;
    const head = '<div class="rd-title dep-head"><span>' + escText(st.opts.title || "模型依赖") +
      (st.opts.subtitle ? '<small class="dep-sub">' + escText(st.opts.subtitle) + '</small>' : '') + '</span>' +
      '<button class="icon-btn dep-close" type="button" aria-label="关闭">' +
      '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<div class="dep-summary">' +
      '<span class="dep-badge ok">本地 ' + s.local + '</span>' +
      (s.ambiguous ? '<span class="dep-badge warn">待确认 ' + s.ambiguous + '</span>' : '') +
      '<span class="dep-badge miss">缺失 ' + s.missing + '</span>' +
      (report ? '<span class="dep-dim">扫描 ' + Number(report.scanned_items || 0) + ' 个资源' +
        (report.truncated ? '（已截断）' : '') + '</span>' : '') +
      '<span class="dep-spacer"></span>' +
      (report ? '<button class="btn dep-refresh" type="button">刷新</button>' : '') +
      '<button class="btn dep-recipe" type="button">导出配方</button>' +
      '<button class="btn dep-exact-all" type="button">补齐可确定项</button>' +
      '</div>' +
      (st.busy ? '<div class="dep-note">正在预检或提交下载…</div>' : '') +
      (st.message ? '<div class="dep-status dep-message">' + escText(st.message) + '</div>' : '');
    const body = st.loading
      ? '<div class="dep-note">正在解析本地模型库…</div>'
      : (st.error ? '<div class="dep-error">' + escText(st.error) + '</div>' :
        ((st.refs || []).length ? st.refs.map((item, i) => cardHtml(item, i)).join("") :
          '<div class="dep-note">没有可解析的模型引用。</div>'));
    st.dlg.innerHTML = head + preflightHtml(st) + '<div class="dep-body">' + body + '</div>' +
      '<div class="rd-actions"><button class="btn dep-close" type="button">关闭</button></div>';
  }

  async function doResolve() {
    const st = current;
    if (!st) return;
    st.loading = true;
    st.error = "";
    render();
    try {
      const payload = asJson(await api.call("resolve_model_dependencies", st.opts.refs, false));
      if (current !== st) return;
      if (!payload.ok) throw new Error(payload.msg || "解析失败");
      st.refs = mergeResolved(st.opts.refs, payload);
      st.loading = false;
      render();
      if (st.opts.autoSearch && st.refs.length === 1 && !st.refs[0].match.local) {
        await searchOne(0);
      }
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    }
  }

  function findCandidate(itemIndex, modelIndex) {
    const item = current && current.refs[itemIndex];
    if (!item) return null;
    const model = (item.candidates || [])[modelIndex];
    if (!model) return null;
    const sel = selectedFor(item, modelIndex);
    const version = (model.versions || [])[sel.versionIndex];
    if (!version) return null;
    return { item, model, version, sel };
  }

  async function searchOne(itemIndex) {
    const st = current;
    if (!st) return;
    const item = st.refs[itemIndex];
    if (!item) return;
    const input = st.dlg.querySelector('.dep-query[data-key="' + itemIndex + '"]');
    if (input) item.query = input.value.trim();
    const nsfw = st.dlg.querySelector('.dep-nsfw[data-key="' + itemIndex + '"]');
    if (nsfw) item.nsfw = !!nsfw.checked;
    if (!item.query) { item.error = "搜索词为空"; render(); return; }
    item.searchState = "loading";
    item.error = "";
    render();
    try {
      const payload = asJson(await api.call("search_model_candidates", item.query, 8, item.nsfw));
      if (current !== st) return;
      if (!payload.ok) throw new Error(payload.msg || "搜索失败");
      item.candidates = Array.isArray(payload.items) ? payload.items : [];
      item.selections = {};
      item.searchState = "done";
      render();
    } catch (e) {
      if (current !== st) return;
      item.searchState = "done";
      item.error = String(e && e.message || e);
      render();
    }
  }

  function resultText(r) {
    if (r.ok) return "已提交" + (r.task_id ? " · " + r.task_id : "") + (r.dest_dir ? " · " + r.dest_dir : "");
    if (r.skipped) return r.msg || "已存在，未重复下载";
    if (r.cancelled) return r.msg || "已取消下载";
    return r.msg || "提交失败";
  }

  function fmtBytes(n) {
    const value = Number(n || 0);
    if (!value) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0, v = value;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return (i ? v.toFixed(1) : Math.round(v)) + " " + units[i];
  }

  function preflightKey(modelId, versionId, fileId) {
    return [String(modelId || ""), String(versionId || ""), String(fileId || "")].join("|");
  }

  function submitDownload(st, items, label, context) {
    st.busy = true;
    st.message = "正在提交 " + items.length + " 个下载…";
    render();
    return Promise.resolve(api.call("download_model_dependencies", items)).then((raw) => {
      if (current !== st) return;
      const payload = asJson(raw);
      st.busy = false;
      if (!payload.ok && payload.requires_api_key) {
        st.message = payload.msg || "请先填写 Civitai API Key";
      } else if (!payload.ok && !Array.isArray(payload.items)) {
        st.message = payload.msg || "下载提交失败";
      } else {
        const results = Array.isArray(payload.items) ? payload.items : [];
        const taskIds = Array.isArray(payload.task_ids) ? payload.task_ids : [];
        if (context && Number.isInteger(context.itemIndex) && results[0]) {
          const item = st.refs[context.itemIndex];
          if (item) item.status = resultText(results[0]);
        }
        for (const r of results) {
          for (const item of st.refs) {
            const m = item.match || {};
            if ((r.model_id && String(m.model_id) === String(r.model_id)) ||
                (r.version_id && String(m.version_id) === String(r.version_id))) {
              item.status = resultText(r);
            }
          }
        }
        st.message = label + "：成功 " + results.filter((r) => r.ok || r.skipped).length +
          " / " + results.length + (taskIds.length ? "，任务 " + taskIds.length + " 个" : "");
      }
      render();
      if (typeof window.showToast === "function") window.showToast(st.message);
    }).catch((e) => {
      if (current !== st) return;
      st.busy = false;
      st.message = String(e && e.message || e);
      render();
    });
  }

  function downloadItems(items, label, context) {
    const st = current;
    if (!st) return Promise.resolve();
    if (!items.length) { st.message = "没有可下载的确定项"; render(); return Promise.resolve(); }
    st.preflight = null;
    st.busy = true;
    st.message = "正在预检体积、落点与磁盘空间…";
    render();
    return Promise.resolve(api.call("download_preflight", items)).then((raw) => {
      if (current !== st) return;
      const preview = asJson(raw);
      st.busy = false;
      if (!preview.ok) {
        st.message = preview.msg || "下载预检失败";
        render();
        return;
      }
      const usable = (preview.items || []).filter((item) => item.ok && !item.skip);
      if (!usable.length) {
        const failed = (preview.items || []).filter((item) => !item.ok);
        st.message = failed.length
          ? (failed[0].msg || "预检没有可提交的文件")
          : "全部已存在或在下载队列中，无需重复下载";
        render();
        return;
      }
      st.preflight = { preview, items, label, context };
      st.message = "";
      render();
    }).catch((e) => {
      if (current !== st) return;
      st.busy = false;
      st.message = "下载预检失败：" + String((e && e.message) || e);
      render();
    });
  }

  function preflightItems(st) {
    const p = st && st.preflight && st.preflight.preview;
    const originals = (st && st.preflight && st.preflight.items) || [];
    const rows = (p && p.items) || [];
    const byKey = new Map();
    for (const row of rows) {
      byKey.set(preflightKey(row.model_id, row.version_id, row.file_id), row);
    }
    const out = [];
    for (const original of originals) {
      const ids = Array.isArray(original.file_ids) ? original.file_ids : [];
      if (ids.length) {
        const keep = ids.filter((fid) => {
          const row = byKey.get(preflightKey(original.model_id, original.version_id, fid));
          return !!row && row.ok && !row.skip;      // 预检没回报的文件不提交，保证一一对应
        });
        if (keep.length) out.push(Object.assign({}, original, { file_ids: keep }));
        continue;
      }
      const row = rows.find((it) => it.ok && !it.skip &&
        String(it.model_id) === String(original.model_id) &&
        String(it.version_id) === String(original.version_id));
      if (row) out.push(original);
    }
    return out;
  }

  function confirmPreflight() {
    const st = current;
    if (!st || !st.preflight) return;
    const { preview, label, context } = st.preflight;
    if ((preview.blockers || []).some((b) => b.code === "disk_space")) {
      st.message = "磁盘空间不足，已阻止提交；请更换目标目录或清理空间";
      render();
      return;
    }
    const items = preflightItems(st);
    st.preflight = null;
    if (!items.length) {
      st.message = "预检没有可提交的未跳过文件";
      render();
      return;
    }
    submitDownload(st, items, label, context);
  }

  function preflightHtml(st) {
    const stp = st && st.preflight;
    if (!stp) return "";
    const p = stp.preview || {};
    const totals = p.totals || {};
    const rows = Array.isArray(p.items) ? p.items : [];
    const errors = rows.filter((item) => !item.ok);
    const diskBlocked = (p.blockers || []).some((b) => b.code === "disk_space");
    const list = rows.filter((item) => item.ok).slice(0, 50).map((item) => {
      const dest = item.dest_path || "";
      return '<div class="dep-pf-item' + (item.skip ? " skip" : "") + '">' +
        '<span class="dep-pf-name" title="' + escText(dest) + '">' + escText(item.name || "未命名文件") + "</span>" +
        '<span class="dep-dim">' + (item.size_known ? fmtBytes(item.size) : "体积未知") + "</span>" +
        (item.skip ? '<span class="dep-badge ok">' + escText(item.skip_reason || "跳过") + "</span>" : "") +
        '<span class="dep-pf-dest" title="' + escText(dest) + '">' + escText(dest) + "</span>" +
        "</div>";
    }).join("");
    const vols = (totals.volumes || []).map((v) => {
      const known = Number(v.need || 0);
      const free = v.free == null ? "未知" : fmtBytes(v.free);
      const short = v.enough === false;
      const unknown = v.enough == null;
      return '<div class="dep-pf-vol' + (short ? " bad" : "") + '">' +
        escText(v.volume || "?") + " · 需要 " + (known ? fmtBytes(known) : "未知") +
        (Number(v.unknown || 0) ? " + " + Number(v.unknown) + " 个体积未知" : "") +
        " · 剩余 " + free + (short ? " · 不足" : unknown ? " · 空间未知" : "") + "</div>";
    }).join("");
    return '<div class="dep-pf" role="alert">' +
      '<div class="dep-pf-head"><strong>下载预检</strong><span class="dep-dim">' +
        Number(totals.items || rows.length) + " 项 · 需下载 " + fmtBytes(totals.need_bytes || 0) +
        (Number(totals.unknown_size || 0) ? " + " + Number(totals.unknown_size) + " 个体积未知" : "") +
        (Number(totals.skip || 0) ? " · 跳过 " + Number(totals.skip) : "") + "</span></div>" +
      '<div class="dep-pf-list">' + list + "</div>" + vols +
      (errors.length ? '<div class="dep-error">' + errors.slice(0, 5).map((e) =>
        escText(e.name || e.file_id || e.msg || "预检失败")).join("；") + "</div>" : "") +
      ((p.warnings || []).length ? '<div class="dep-note">' + p.warnings.slice(0, 5).map(escText).join("<br/>") + "</div>" : "") +
      '<div class="dep-pf-actions">' +
        (diskBlocked
          ? '<span class="dep-error">磁盘空间不足，已阻止提交</span>'
          : '<button class="btn btn-primary dep-pf-yes" type="button">确认下载</button>') +
        '<button class="btn dep-pf-cancel" type="button">取消</button></div></div>';
  }

  function downloadCandidate(itemIndex, modelIndex) {
    const found = findCandidate(itemIndex, modelIndex);
    if (!found) return;
    const { item, model, version, sel } = found;
    const file = (version.files || []).find((f) => String(f.id) === String(sel.fileId));
    if (!file) { item.status = "该版本没有可下载的权重文件"; render(); return; }
    downloadItems([{
      model_id: model.id, version_id: version.id, file_ids: [file.id],
    }], "下载 " + (file.name || model.name || "模型"), { itemIndex });
  }

  function downloadExact(itemIndex) {
    const st = current;
    const item = st && st.refs[itemIndex];
    if (!item) return;
    const m = item.match || {};
    if (!m.version_id && !m.model_id) { item.status = "缺少可下载的模型/版本 ID"; render(); return; }
    downloadItems([{ model_id: m.model_id || "", version_id: m.version_id || "" }],
      "补齐 " + (m.name || "模型"), { itemIndex });
  }

  function downloadAllExact() {
    const st = current;
    if (!st) return;
    const items = [];
    for (const entry of st.refs) {
      const m = entry.match || {};
      if (m.local || m.ambiguous || m.match !== "exact") continue;
      if (!m.model_id && !m.version_id) continue;
      items.push({ model_id: m.model_id || "", version_id: m.version_id || "" });
    }
    downloadItems(items, "补齐可确定项");
  }

  function exportRecipe() {
    const st = current;
    if (!st) return;
    const refs = [];
    for (const entry of st.refs || []) {
      const m = entry.match || {};
      const ref = { name: m.name || m.ref || "" };
      if (m.model_id) ref.modelId = m.model_id;
      if (m.version_id) ref.modelVersionId = m.version_id;
      if (m.type) ref.type = m.type;
      if (m.base) ref.baseModel = m.base;
      if (ref.name || ref.modelId || ref.modelVersionId) refs.push(ref);
    }
    if (!refs.length) { st.message = "没有可导出的模型引用"; render(); return; }
    if (!window.CftRecipe) { st.message = "配方脚本未加载，请刷新页面"; render(); return; }
    window.CftRecipe.exportRefs({ refs, title: "模型依赖配方", kind: "refs" });
  }

  async function refreshReport() {
    const st = current;
    if (!st) return;
    st.loading = true;
    render();
    try {
      const payload = asJson(await api.call("library_dependency_report", 10000, true));
      if (current !== st) return;
      st.loading = false;
      if (!payload.ok) throw new Error(payload.msg || "读取失败");
      st.report = payload;
      st.refs = normalizeReport(payload);
      st.message = "已刷新：" + Number(payload.scanned_items || 0) + " 个资源";
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    }
  }

  function onClick(e) {
    const st = current;
    if (!st) return;
    if (e.target.closest(".dep-close")) { close(); return; }
    if (e.target.closest(".dep-pf-yes")) { confirmPreflight(); return; }
    if (e.target.closest(".dep-pf-cancel")) {
      st.preflight = null;
      st.message = "已取消下载";
      render();
      return;
    }
    if (e.target.closest(".dep-exact-all")) { downloadAllExact(); return; }
    if (e.target.closest(".dep-recipe")) { exportRecipe(); return; }
    if (e.target.closest(".dep-refresh")) { refreshReport(); return; }
    const openModel = e.target.closest(".dep-open-model");
    if (openModel) {
      const path = openModel.dataset.path || "";
      close();
      if (typeof window.switchPage === "function") window.switchPage("models");
      if (typeof window.showModelDetail === "function") {
        Promise.resolve(window.showModelDetail(path)).catch(() => { });
      }
      return;
    }
    const search = e.target.closest(".dep-search,.dep-search-run");
    if (search) {
      const idx = Number(search.dataset.key);
      if (Number.isFinite(idx)) searchOne(idx);
      return;
    }
    const exact = e.target.closest(".dep-exact");
    if (exact) { downloadExact(Number(exact.dataset.key)); return; }
    const dl = e.target.closest(".dep-download");
    if (dl) { downloadCandidate(Number(dl.dataset.key), Number(dl.dataset.model)); return; }
  }

  function onInput(e) {
    const st = current;
    if (!st) return;
    const input = e.target.closest(".dep-query");
    if (input) {
      const item = st.refs[Number(input.dataset.key)];
      if (item) item.query = input.value;
    }
  }

  function onChange(e) {
    const st = current;
    if (!st) return;
    const nsfw = e.target.closest(".dep-nsfw");
    if (nsfw) {
      const item = st.refs[Number(nsfw.dataset.key)];
      if (item) item.nsfw = !!nsfw.checked;
      return;
    }
    const version = e.target.closest(".dep-version");
    if (version) {
      const itemIndex = Number(version.dataset.key), modelIndex = Number(version.dataset.model);
      const found = findCandidate(itemIndex, modelIndex);
      if (!found) return;
      const { item, model } = found;
      const sel = selectedFor(item, modelIndex);
      sel.versionIndex = Number(version.value) || 0;
      const v = (model.versions || [])[sel.versionIndex] || {};
      const file = (v.files || []).find((f) => f.primary) || (v.files || [])[0];
      sel.fileId = file ? file.id : null;
      const select = st.dlg.querySelector('[data-file-select="' + itemIndex + '-' + modelIndex + '"]');
      if (select) {
        select.innerHTML = (v.files || []).length
          ? v.files.map((f) => '<option value="' + escText(f.id) + '">' +
            escText((f.name || ("#" + f.id)) + " · " + fmt(f.size_kb) + (f.type ? " · " + f.type : "")) + '</option>').join("")
          : '<option value="">该版本没有可下载的权重文件</option>';
      }
      return;
    }
    const file = e.target.closest(".dep-file");
    if (file) {
      const itemIndex = Number(file.dataset.key), modelIndex = Number(file.dataset.model);
      const found = findCandidate(itemIndex, modelIndex);
      if (!found) return;
      selectedFor(found.item, modelIndex).fileId = file.value || null;
    }
  }

  function open(opts) {
    close();
    const options = opts || {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog dep-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", options.title || "模型依赖");
    const st = {
      opts: options, mask, dlg, refs: [], report: options.report || null,
      loading: false, error: "", busy: false, message: "", preflight: null,
      aiOff: null,
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("dependencies", close,
        { group: "dialogs", kind: "info", title: options.title || "模型依赖", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("input", onInput);
    dlg.addEventListener("change", onChange);
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    if (st.report) {
      st.refs = normalizeReport(st.report);
      render();
      if (st.report.truncated) {
        st.message = "资源库条目超过本次扫描上限，结果已截断。";
        render();
      }
    } else {
      doResolve();
    }
  }

  function openSearch(opts) {
    const o = opts || {};
    const name = o.name || o.query || "";
    const ref = { name, ref: name };
    if (o.model_id || o.modelId) ref.modelId = o.model_id || o.modelId;
    if (o.version_id || o.versionId) ref.modelVersionId = o.version_id || o.versionId;
    if (o.type) ref.type = o.type;
    if (o.base) ref.baseModel = o.base;
    open({ refs: [ref], title: o.title || "模型依赖", autoSearch: true });
  }

  function openReport(report) {
    open({ report, title: "依赖缺失总览" });
  }

  window.CftModelDeps = { open, openSearch, openReport, close };
})();
