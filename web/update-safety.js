/* 更新影响与更新日志：影响只读；回滚先确认，旧版在→只回收新版，旧版缺失→只恢复旧版。 */
(function () {
  "use strict";

  const escText = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const icon = (name) => '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const say = (msg) => {
    if (typeof window.showToast === "function") window.showToast(msg);
    else if (typeof window.setStatus === "function") window.setStatus(msg);
  };
  const fmtSize = (n) => (typeof window.fmtSize === "function" ? window.fmtSize(Number(n || 0)) : String(n || 0));
  const fmtTime = (ts) => {
    const n = Number(ts || 0);
    if (!n) return "—";
    try { return new Date(n * 1000).toLocaleString(); } catch (_) { return String(n); }
  };
  const STATUS = {
    queued: { text: "已入队", cls: "info" },
    done: { text: "已完成", cls: "ok" },
    failed: { text: "失败/中断", cls: "miss" },
  };
  const ROLLBACK = {
    done: "已回滚",
    redownload_queued: "旧版重新下载中",
    skipped: "旧版已存在，未重复下载",
    failed: "旧版恢复失败",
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

  function shell(mode, title, subtitle) {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog usage-dialog upd-safety-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", title);
    const st = {
      mode, mask, dlg, title, subtitle, data: null, loading: true, error: "",
      message: "", pendingRollback: "", impactPaths: [], versionId: "", aiOff: null,
      openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register(mode === "journal" ? "update_journal" : "update_impact", close,
          { group: "dialogs", kind: "info", title, el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    return st;
  }

  function head() {
    return '<div class="insp-head"><div><h3>' + escText(current.title) + '</h3>' +
      '<div class="insp-sub">' + escText(current.subtitle || "") + '</div></div>' +
      '<button class="icon-btn usage-close" type="button" aria-label="关闭">' + icon("x") + '</button></div>';
  }

  function messageHtml() {
    if (current.error) return '<div class="insp-sec"><div class="usage-warn">' + escText(current.error) + '</div></div>';
    if (current.loading) return '<div class="insp-sec"><div class="insp-sub">读取中…</div></div>';
    return current.message ? '<div class="insp-sec"><div class="usage-inline-line">' + escText(current.message) + '</div></div>' : "";
  }

  function badge(text, cls) {
    return '<span class="insp-badge ' + (cls || "") + '">' + escText(text) + '</span>';
  }

  function sampleLine(samples) {
    const all = [];
    (samples && samples.media || []).forEach((x) => all.push("资源库：" + (x.filename || x.path || "")));
    (samples && samples.workflow || []).forEach((x) => all.push("工作流：" + (x.title || x.path || "")));
    return all.length ? '<div class="usage-inline-note">' + escText(all.slice(0, 4).join(" ｜ ")) + '</div>' : "";
  }

  function impactItemHtml(item) {
    const u = item.usage || {};
    const warn = item.warnings || [];
    return '<div class="insp-sec upd-impact-item">' +
      '<div class="insp-sec-h"><strong>' + escText(item.model_name || item.name) + '</strong>' +
      badge(u.usage_count ? ("被引用 " + u.usage_count + " 处") : "未发现引用", u.usage_count ? "warn" : "") +
      badge(item.new_name ? ("→ " + item.new_name) : "新版未知", "info") + '</div>' +
      '<div class="insp-kv">' +
      '<span>本地版本</span><span>' + escText((item.local_name || "未知") + (item.base ? " ｜ " + item.base : "")) + '</span>' +
      '<span>新版版本</span><span>' + escText((item.new_name || "未知") + (item.new_base ? " ｜ " + item.new_base : "")) + '</span>' +
      '<span>新版体积</span><span>' + escText(item.new_bytes ? fmtSize(item.new_bytes) : "未知") + '</span>' +
      '<span>目标目录</span><span>' + escText(item.target_dir || "—") +
      (!item.dir_exists ? "（不存在）" : (item.dir_writable ? "" : "（不可写）")) + '</span>' +
      '<span>剩余空间</span><span>' + escText(item.free_bytes == null ? "未知" : fmtSize(item.free_bytes)) + '</span>' +
      '<span>最后使用</span><span>' + escText(fmtTime(u.last_used)) + '</span>' +
      '</div>' +
      sampleLine(item.samples) +
      (warn.length ? '<ul class="insp-list">' + warn.map((w) => '<li>' + escText(w) + '</li>').join("") + '</ul>' : "") +
      '<div class="insp-actions">' +
      '<button class="btn" type="button" data-act="folder" data-path="' + escText(item.path) + '">' + icon("folder") + '位置</button>' +
      (item.new_url ? '<button class="btn" type="button" data-act="site" data-url="' + escText(item.new_url) + '">打开新版页面</button>' : "") +
      '<button class="btn" type="button" data-act="profile" data-path="' + escText(item.path) + '">查看引用</button>' +
      '</div></div>';
  }

  function impactHtml() {
    const d = current.data || {};
    const s = d.summary || {};
    const warnings = d.warnings || [];
    const coverage = d.coverage || {};
    return head() +
      '<div class="insp-body">' + messageHtml() +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>影响摘要</strong>' +
      badge("模型 " + Number(s.count || 0)) +
      badge("有引用 " + Number(s.referenced || 0), Number(s.referenced || 0) ? "warn" : "ok") +
      badge("需注意 " + Number(s.with_warnings || 0), Number(s.with_warnings || 0) ? "warn" : "ok") +
      badge("新版合计 " + fmtSize(s.total_new_bytes || 0)) + '</div>' +
      '<div class="insp-kv">' +
      '<span>引用统计</span><span>' + escText(coverage.media_ready ? "资源库已扫描" : "资源库未扫描；引用数可能偏低") + '</span>' +
      '<span>工作流</span><span>' + escText(Number(coverage.workflows_scanned || 0) + " 个已解析") + '</span>' +
      '</div>' +
      (warnings.length ? '<ul class="insp-list">' + warnings.map((w) => '<li>' + escText(w) + '</li>').join("") + '</ul>' : "") +
      '<div class="insp-actions"><button class="btn" type="button" data-act="journal">' + icon("clock") + '更新记录</button>' +
      '<button class="btn" type="button" data-act="reload">' + icon("refresh") + '重新分析</button></div></div>' +
      (d.items || []).map(impactItemHtml).join("") +
      '</div>' +
      '<div class="rd-actions"><button class="btn btn-primary" type="button" data-act="close">关闭</button></div>';
  }

  function journalRowHtml(entry) {
    const st = STATUS[entry.status] || { text: entry.status || "未知", cls: "" };
    const rb = entry.rollback || {};
    const oldExists = !!entry.old_exists;
    const pending = current.pendingRollback === entry.id;
    const label = oldExists ? "回滚（移新版到回收站）" : "重新下载旧版";
    const can = !(rb.status === "done" || rb.status === "redownload_queued" || rb.status === "skipped");
    return '<div class="insp-sec upd-journal-row">' +
      '<div class="insp-sec-h"><strong>' + escText(entry.model_name || (entry.old_path || "").split(/[\\/]/).pop() || entry.id) + '</strong>' +
      badge(st.text, st.cls) +
      (oldExists ? badge("旧版在", "ok") : badge("旧版不在", "warn")) +
      (entry.new_exists ? badge("新版在", "info") : badge("新版不在", "mut")) +
      (rb.status ? badge(ROLLBACK[rb.status] || rb.status, rb.status === "done" ? "ok" : "info") : "") + '</div>' +
      '<div class="insp-kv">' +
      '<span>版本</span><span>' + escText((entry.old_name || entry.old_version || "旧版未知") + " → " + (entry.new_name || entry.new_version || "新版未知")) + '</span>' +
      '<span>旧版文件</span><span>' + escText(entry.old_path || "—") + '</span>' +
      '<span>新版文件</span><span>' + escText(entry.new_path || "（下载完成后回填）") + '</span>' +
      '<span>入队时间</span><span>' + escText(fmtTime(entry.created_at)) + '</span>' +
      (entry.note ? '<span>说明</span><span>' + escText(entry.note) + '</span>' : "") +
      (rb.msg ? '<span>回滚结果</span><span>' + escText(rb.msg) + '</span>' : "") +
      '</div>' +
      '<div class="insp-actions">' +
      (oldExists ? '<button class="btn" type="button" data-act="open" data-path="' + escText(entry.old_path) + '">打开旧版</button>' : "") +
      (entry.new_exists ? '<button class="btn" type="button" data-act="open" data-path="' + escText(entry.new_path) + '">打开新版</button>' : "") +
      (can ? '<button class="btn ' + (pending ? "btn-danger" : "") + '" type="button" data-act="rollback" data-id="' + escText(entry.id) + '">' +
        (pending ? "确认" + label : label) + '</button>' : "") +
      '</div></div>';
  }

  function journalHtml() {
    const d = current.data || {};
    const items = d.items || [];
    return head() +
      '<div class="insp-body">' + messageHtml() +
      '<div class="insp-sec"><div class="insp-sec-h"><strong>更新记录</strong>' +
      badge("共 " + Number(d.count || 0) + " 条") +
      badge("显示最近 " + Math.min(items.length, 100) + " 条") + '</div>' +
      '<div class="insp-sub">回滚不会覆盖文件：旧版还在时只把新版移入回收站；旧版缺失时只重新下载旧版，新版保留。</div>' +
      '<div class="insp-actions"><button class="btn" type="button" data-act="reload">' + icon("refresh") + '刷新状态</button></div></div>' +
      (items.length ? items.map(journalRowHtml).join("") :
        '<div class="insp-sec"><div class="insp-sub">还没有更新记录。用「更新到…」或「批量更新」入队后，这里会记录旧版/新版与结果。</div></div>') +
      '</div>' +
      '<div class="rd-actions"><button class="btn btn-primary" type="button" data-act="close">关闭</button></div>';
  }

  function render() {
    const st = current;
    if (!st) return;
    const body = st.dlg.querySelector(".insp-body");
    const top = body ? body.scrollTop : 0;
    st.dlg.innerHTML = st.mode === "journal" ? journalHtml() : impactHtml();
    const next = st.dlg.querySelector(".insp-body");
    if (next) next.scrollTop = top;
  }

  async function loadImpact(st) {
    st.loading = true;
    st.error = "";
    render();
    try {
      const args = st.impactPaths.length === 1 && st.versionId
        ? [st.impactPaths, st.versionId] : [st.impactPaths];
      const data = asJson(await api.call("update_impact", ...args));
      if (current !== st) return;
      st.loading = false;
      if (!data.ok) throw new Error(data.msg || "影响分析失败");
      st.data = data;
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    }
  }

  async function loadJournal(st, refresh) {
    st.loading = true;
    st.error = "";
    render();
    try {
      const data = asJson(await api.call("update_journal", !!refresh));
      if (current !== st) return;
      st.loading = false;
      if (!data.ok) throw new Error(data.msg || "更新日志读取失败");
      st.data = data;
      render();
    } catch (e) {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    }
  }

  function openImpact(paths, versionId) {
    const list = Array.isArray(paths) ? paths.filter(Boolean) : (paths ? [paths] : []);
    const st = shell("impact", "更新影响分析",
      "只读：引用次数、底模兼容性、目标目录与空间；不会下载、覆盖或删除任何文件。");
    st.impactPaths = list;
    st.versionId = String(versionId || "");
    loadImpact(st);
  }

  function openJournal() {
    const st = shell("journal", "更新记录",
      "更新入队与结果；回滚必须二次确认，删除只走回收站。");
    loadJournal(st, true);
  }

  function doRollback(st, entryId) {
    const entry = ((st.data && st.data.items) || []).find((x) => x.id === entryId);
    if (!entry) return;
    if (st.pendingRollback !== entryId) {
      st.pendingRollback = entryId;
      st.message = entry.old_exists
        ? "再次点击「确认回滚」才会把新版移入回收站；旧版保持原位，可从系统回收站还原。"
        : "再次点击「确认重新下载旧版」才会入队；新版文件不会被删除。";
      render();
      return;
    }
    st.pendingRollback = "";
    st.message = "正在处理…";
    render();
    api.call("rollback_update", entryId, true).then((raw) => {
      if (current !== st) return;
      const r = asJson(raw);
      st.message = r.msg || (r.ok ? "已完成" : "回滚失败");
      loadJournal(st, true);
      say(st.message);
    }).catch((e) => {
      if (current !== st) return;
      st.message = String(e && e.message || e);
      render();
    });
  }

  function onClick(e) {
    const st = current;
    if (!st) return;
    if (e.target.closest(".usage-close")) { close(); return; }
    const act = e.target.closest("[data-act]");
    if (!act) return;
    const action = act.dataset.act;
    if (action === "close") { close(); return; }
    if (action === "reload") {
      st.message = "";
      if (st.mode === "journal") loadJournal(st, true); else loadImpact(st);
      return;
    }
    if (action === "folder") {
      api.call("open_in_folder", act.dataset.path).then((raw) => {
        const r = asJson(raw);
        if (!r.ok && r.msg) say(r.msg);
      }).catch(() => say("打开位置失败"));
      return;
    }
    if (action === "open") {
      api.call("open_in_folder", act.dataset.path).then((raw) => {
        const r = asJson(raw);
        if (!r.ok) say(r.msg || "文件不存在或已被移动");
      }).catch(() => say("打开位置失败"));
      return;
    }
    if (action === "site") {
      if (act.dataset.url) api.call("open_url", act.dataset.url);
      return;
    }
    if (action === "profile") {
      const path = act.dataset.path;
      close();
      if (window.CftUsage) window.CftUsage.openProfile(path);
      return;
    }
    if (action === "journal") { openJournal(); return; }
    if (action === "rollback") { doRollback(st, act.dataset.id); return; }
  }

  window.CftUpdateSafety = { openImpact, openJournal, close };
})();
