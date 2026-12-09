/* 全局检索命令面板：只读跨库搜索，动作只跳到现有页面。 */
(function () {
  "use strict";

  const escText = (s) => (typeof window.esc === "function" ? window.esc(s) : String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;"));
  const tr = (key, fallback) => {
    const value = window.CFTI18n && typeof window.CFTI18n.t === "function"
      ? window.CFTI18n.t(key) : "";
    return value && value !== key ? value : (fallback || key);
  };
  const asJson = (raw) => {
    if (typeof raw === "string") {
      try { return JSON.parse(raw || "{}"); } catch (_) { return {}; }
    }
    return raw || {};
  };
  const GROUP_META = {
    models: { label: "模型", icon: "layers" },
    media: { label: "资源", icon: "image" },
    workflows: { label: "Workflow", icon: "workflow" },
    downloads: { label: "下载", icon: "download" },
    tags: { label: "Tags", icon: "tag" },
  };
  const MATCH_LABEL = {
    name: "名称", path: "路径", model: "模型", tag: "Tags",
    prompt: tr("search.match.prompt", "Prompt"),
    notes: tr("search.match.notes", "Notes"),
    workflow: tr("search.match.workflow", "Workflow"),
    error: tr("search.match.error", "Failure reason"),
    tags: tr("search.match.tags", "Tags"),
    fts: tr("search.match.fts", "Full text"),
  };
  const DEBOUNCE_MS = 140;
  const PAGE_SIZE = 20;

  let current = null;

  function icon(name) {
    return '<svg class="gs-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
      'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<use href="#i-' + name + '"/></svg>';
  }
  function cssEsc(value) {
    const text = String(value == null ? "" : value);
    return window.CSS && typeof window.CSS.escape === "function"
      ? window.CSS.escape(text) : text.replace(/["\\]/g, "\\$&");
  }
  function setStatus(text) {
    if (typeof window.setStatus === "function") window.setStatus(text);
  }

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    st.req++;
    if (st.timer) clearTimeout(st.timer);
    if (st.onDocKey) document.removeEventListener("keydown", st.onDocKey);
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
  }

  function syntaxHtml() {
    const chips = ["type:lora", "base:sdxl", "author:", "tag:", "kind:models"];
    return '<div class="gs-syntax"><span class="gs-syntax-title">' + escText(tr("search.syntax", "查询语法")) +
      "</span>" + chips.map((chip) =>
        '<button type="button" class="gs-syntax-chip" data-gs-syntax="' + escText(chip) + '">' +
        escText(chip) + "</button>").join("") +
      '<span class="gs-syntax-hint">' + escText(tr("search.syntaxHint", "按字段收窄结果；引号内可含空格")) + "</span></div>";
  }

  function recentHtml(st) {
    const items = st.recent || [];
    if (!items.length) return "";
    return '<div class="gs-saved gs-recent"><div class="gs-saved-h">' +
      escText(tr("search.recent", "最近搜索")) +
      '<button type="button" class="gs-recent-clear" data-gs-recent-clear="1">' +
      escText(tr("search.clearRecent", "清除")) + "</button></div>" +
      items.map((query) => '<button type="button" class="gs-recent-row" data-gs-recent="' +
        escText(query) + '">' + escText(query) + "</button>").join("") + "</div>";
  }

  function savedHtml(st) {
    const items = st.saved || [];
    if (!items.length) {
      return '<div class="gs-saved"><div class="gs-saved-h">' + escText(tr("search.saved", "保存的搜索")) +
        '</div><div class="gs-saved-empty">' + escText(tr("search.savedEmpty", "还没有保存的搜索")) + "</div></div>";
    }
    return '<div class="gs-saved"><div class="gs-saved-h">' + escText(tr("search.saved", "保存的搜索")) +
      "</div>" + items.map((item) =>
        '<div class="gs-saved-item" data-gs-saved-id="' + escText(item.id) + '">' +
        '<button type="button" class="gs-saved-run" data-gs-saved-run="' + escText(item.id) + '" ' +
        'title="' + escText(item.query) + '"><b>' + escText(item.name || item.query) + "</b>" +
        '<span>' + escText(item.query) + "</span></button>" +
        '<button type="button" class="gs-saved-rename" data-gs-saved-rename="' + escText(item.id) + '" ' +
        'aria-label="' + escText(tr("search.rename", "重命名")) + '">✎</button>' +
        '<button type="button" class="gs-saved-del" data-gs-saved-del="' + escText(item.id) + '" ' +
        'aria-label="' + escText(tr("search.remove", "删除保存的搜索")) + '" title="' +
        escText(tr("search.remove", "删除保存的搜索")) + '">×</button></div>').join("") + "</div>";
  }

  function renderIdle(st) {
    st.items = [];
    st.selected = 0;
    st.offset = 0;
    st.query = "";
    st.body.innerHTML = '<div class="gs-state"><b>跨库搜索</b>' +
      '<span>输入模型名、文件名、路径、提示词片段、标签或下载记录；结果只读，不会打开或修改文件。</span>' +
      '<span class="gs-state-tip">试试：模型名 · 工作流文件名 · <kbd>Ctrl K</kbd> 随时呼出</span></div>' +
      syntaxHtml() + savedHtml(st) + recentHtml(st);
    st.summary.textContent = "";
  }

  async function loadRecent(st) {
    st.recent = [];
    try {
      const data = asJson(await api.call("recent_searches_list"));
      if (data && data.ok) st.recent = Array.isArray(data.items) ? data.items : [];
    } catch (_) { }
    if (current !== st) return;
    const host = st.body.querySelector(".gs-recent");
    if (host) host.outerHTML = recentHtml(st);
  }

  async function loadSaved(st) {
    st.saved = [];
    try {
      const data = asJson(await api.call("saved_searches_list"));
      if (data && data.ok) st.saved = Array.isArray(data.items) ? data.items : [];
    } catch (_) { }
    if (current !== st) return;
    const host = st.body.querySelector(".gs-saved");
    if (host) host.outerHTML = savedHtml(st);
  }

  function renderLoading(st) {
    st.body.innerHTML = '<div class="gs-state"><span>检索中…</span></div>';
    st.summary.textContent = "检索中";
  }

  function renderError(st, message) {
    st.items = [];
    st.body.innerHTML = '<div class="gs-state err">检索失败：' + escText(message) + "</div>";
    st.summary.textContent = "";
  }

  function renderResults(st, data) {
    st.items = [];
    const groups = Array.isArray(st.groups) ? st.groups : [];
    for (const group of groups) {
      for (const item of (Array.isArray(group.items) ? group.items : [])) {
        st.items.push(Object.assign({ kind: group.kind }, item));
      }
    }
    st.selected = 0;
    const warnings = (Array.isArray(data.warnings) ? data.warnings : [])
      .map((text) => '<div class="gs-warn">' + escText(text) + "</div>").join("") +
      (data.index && data.index.used === false
        ? '<div class="gs-warn">' + escText(data.index.exists
          ? tr("search.indexStale", "Local search index is stale; results may not be current")
          : tr("search.indexMissing", "Local search index is not built; results come from per-source scanning")) +
          (data.index.exists ? "" : ' <button type="button" class="gs-syntax-chip" data-gs-rebuild="1">' +
            escText(tr("search.indexRebuild", "Rebuild local index")) + "</button>") + "</div>"
        : "");
    if (!st.items.length) {
      st.body.innerHTML = warnings || '<div class="gs-state"><b>没有匹配结果</b><span>换个关键词试试；工作流与资源库需要先扫描过一次。</span></div>';
      st.summary.textContent = "0 条";
      return;
    }
    let index = 0;
    let html = warnings;
    let more = false;
    for (const group of groups) {
      if (group.next_offset != null) more = true;
      const meta = GROUP_META[group.kind] || { label: group.kind, icon: "search" };
      const items = Array.isArray(group.items) ? group.items : [];
      if (!items.length) continue;
      html += '<div class="gs-group" role="group" aria-label="' + escText(meta.label) + '">' +
        '<div class="gs-group-h">' + icon(meta.icon) + '<span>' + escText(meta.label) + "</span>" +
        '<span class="gs-count">' + escText(String(group.total == null ? items.length : group.total)) + "</span></div>";
      for (const item of items) {
        const key = index++;
        html += '<div class="gs-item' + (key === st.selected ? " is-sel" : "") + '" role="option" ' +
          'aria-selected="' + (key === st.selected ? "true" : "false") + '" data-gs-idx="' + key + '"' +
          ' title="' + escText(item.path || item.title || "") + '">' +
          '<span class="gs-item-icon">' + icon(meta.icon) + "</span>" +
          '<span class="gs-item-main"><span class="gs-item-title">' + escText(item.title || "(未命名)") + "</span>" +
          '<span class="gs-item-sub">' + escText(item.subtitle || item.path || "") + "</span></span>" +
          '<span class="gs-match">' + escText(MATCH_LABEL[item.match] || "结果") + "</span></div>";
      }
      html += "</div>";
    }
    if (more) {
      html += '<button type="button" class="gs-more" data-gs-more="1">' +
        escText(tr("search.loadMore", "加载更多")) + "</button>";
    }
    st.body.innerHTML = html;
    const rebuild = st.body.querySelector("[data-gs-rebuild]");
    if (rebuild) rebuild.onclick = async () => {
      rebuild.disabled = true;
      rebuild.textContent = tr("search.indexBuilding", "Rebuilding local index…");
      try {
        await api.call("search_index_rebuild", false);
        setStatus(tr("search.indexBuilt", "Local index updated"));
        await search(st, st.input.value.trim(), false);
      } catch (_) {
        setStatus(tr("search.indexBuilt", "Local index updated"));
      }
    };
    const sum = groups.reduce((n, group) => n + Math.max(
      Number(group.total || 0), Array.isArray(group.items) ? group.items.length : 0), 0);
    st.summary.textContent = tr("search.summary", "已显示 {shown} / 共 {total} 条")
      .replace("{shown}", String(st.items.length)).replace("{total}", String(sum));
    selectDom(st, false);
  }

  function selectDom(st, scroll) {
    st.body.querySelectorAll(".gs-item").forEach((node) => {
      const on = Number(node.dataset.gsIdx) === st.selected;
      node.classList.toggle("is-sel", on);
      node.setAttribute("aria-selected", on ? "true" : "false");
      if (on && scroll) node.scrollIntoView({ block: "nearest" });
    });
  }

  function move(st, delta) {
    if (!st.items.length) return;
    st.selected = (st.selected + delta + st.items.length) % st.items.length;
    selectDom(st, true);
  }

  function mergeGroups(st, groups, append, offset) {
    if (!append) { st.groups = groups.map((group) => Object.assign({}, group)); return; }
    const byKind = new Map((st.groups || []).map((group) => [group.kind, group]));
    for (const group of groups) {
      const prev = byKind.get(group.kind);
      if (!prev) {
        byKind.set(group.kind, Object.assign({}, group));
        continue;
      }
      prev.items = (prev.items || []).concat(group.items || []);
      prev.total = Math.max(Number(prev.total || 0), Number(group.total || 0));
      prev.offset = offset;
      prev.next_offset = group.next_offset;
    }
    st.groups = Array.from(byKind.values());
  }

  async function search(st, query, append) {
    const req = ++st.req;
    const offset = append ? st.offset : 0;
    if (!append) { st.query = query; st.offset = 0; renderLoading(st); }
    let data = {};
    try {
      data = asJson(await api.call("global_search", query, null, PAGE_SIZE, offset));
    } catch (e) {
      if (req !== st.req) return;
      if (append) setStatus(tr("search.loadFailed", "加载更多失败"));
      else renderError(st, String((e && e.message) || e));
      return;
    }
    if (req !== st.req || current !== st) return;
    if (!data || data.ok === false) {
      if (append) setStatus(tr("search.loadFailed", "加载更多失败"));
      else renderError(st, (data && data.msg) || "未知错误");
      return;
    }
    st.offset = offset + PAGE_SIZE;
    mergeGroups(st, Array.isArray(data.groups) ? data.groups : [], !!append, offset);
    renderResults(st, data);
  }

  async function saveCurrent(st) {
    const query = st.input.value.trim();
    if (!query) return;
    try {
      const data = asJson(await api.call("saved_search_save", "", query, ""));
      if (!data || data.ok === false) throw new Error((data && data.msg) || "save");
      setStatus(tr("search.savedDone", "已保存当前搜索"));
      loadSaved(st);
    } catch (e) {
      setStatus(tr("search.saveFailed", "保存搜索失败") + "：" + String((e && e.message) || e));
    }
  }

  async function deleteSaved(st, entryId) {
    try {
      const data = asJson(await api.call("saved_search_delete", entryId));
      if (!data || data.ok === false) throw new Error((data && data.msg) || "delete");
      st.saved = (st.saved || []).filter((item) => String(item.id) !== String(entryId));
      const host = st.body.querySelector(".gs-saved");
      if (host) host.outerHTML = savedHtml(st);
      setStatus(tr("search.deleted", "已删除保存的搜索"));
    } catch (e) {
      setStatus(tr("search.deleteFailed", "删除保存的搜索失败"));
    }
  }

  function scheduleSearch(st) {
    st.req++;
    if (st.timer) clearTimeout(st.timer);
    const query = st.input.value.trim();
    if (!query) { renderIdle(st); loadSaved(st); return; }
    st.timer = setTimeout(() => { search(st, query, false); }, DEBOUNCE_MS);
  }

  function flashRow(selector, attempts) {
    let left = attempts;
    const tick = () => {
      const row = document.querySelector(selector);
      if (row) {
        row.scrollIntoView({ block: "center" });
        row.classList.add("gs-hit");
        setTimeout(() => row.classList.remove("gs-hit"), 1600);
        return;
      }
      if (--left > 0) setTimeout(tick, 120);
    };
    setTimeout(tick, 60);
  }

  function openDownload(item) {
    if (typeof window.switchPage === "function") window.switchPage("dlmanager");
    if (item.scope === "history") {
      const tab = document.getElementById("dlHistoryTab");
      if (tab) tab.click();
      const searchBox = document.getElementById("dlHistorySearch");
      if (searchBox) {
        searchBox.value = String(item.title || "");
        searchBox.dispatchEvent(new Event("input", { bubbles: true }));
      }
      flashRow('#dlHistoryTable tbody tr[data-history-id="' + cssEsc(item.id) + '"]', 30);
      return;
    }
    const tab = document.getElementById("dlQueueTab");
    if (tab) tab.click();
    flashRow('#dlTable tbody tr[data-task-id="' + cssEsc(item.id) + '"]', 30);
  }

  function openTag(item) {
    if (typeof window.switchPage === "function") window.switchPage("library");
    const value = String(item.id);
    const ensureOption = () => {
      const select = document.getElementById("libTagF");
      if (!select) return null;
      let option = Array.from(select.options).find((opt) => String(opt.value) === value);
      if (!option) {
        option = document.createElement("option");
        option.value = value;
        option.textContent = String(item.title || "").replace(/^#/, "");
        select.appendChild(option);
      }
      select.value = value;
      return select;
    };
    ensureOption();
    if (typeof window.libLoad === "function") {
      Promise.resolve(window.libLoad(true)).then(() => {
        // 筛选下拉可能在 facets 回填时重画；保住本次标签，不再多打一次请求
        if (ensureOption() && typeof lib !== "undefined" && lib.filters) {
          lib.filters.tag_ids = [Number(item.id)];
        }
      }).catch(() => setStatus("资源库筛选失败"));
    }
  }

  function runAction(item) {
    try {
      if (item.action === "model") {
        if (typeof window.switchPage === "function") window.switchPage("models");
        if (typeof window.showModelDetail === "function") {
          Promise.resolve(window.showModelDetail(item.path)).catch(() => setStatus("模型详情打开失败"));
        }
        return;
      }
      if (item.action === "media") {
        if (typeof window.switchPage === "function") window.switchPage("library");
        if (typeof window.libShowDetail === "function") {
          Promise.resolve(window.libShowDetail(Number(item.id))).catch(() => setStatus("资源详情打开失败"));
        }
        return;
      }
      if (item.action === "workflow") {
        if (typeof window.switchPage === "function") window.switchPage("workflow");
        if (typeof window.wfAnalyze === "function") {
          Promise.resolve(window.wfAnalyze(item.path)).catch(() => setStatus("工作流分析失败"));
        }
        return;
      }
      if (item.action === "download") { openDownload(item); return; }
      if (item.action === "tag") { openTag(item); }
    } catch (e) {
      setStatus("跳转失败：" + String((e && e.message) || e));
    }
  }

  function activate(st, index) {
    const item = st.items[index];
    if (!item) return;
    close();
    runAction(item);
  }

  function onKeydown(st, e) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      move(st, e.key === "ArrowDown" ? 1 : -1);
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      activate(st, st.selected);
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  }

  function open(initialQuery) {
    if (current) {
      current.input.focus();
      if (initialQuery != null) {
        current.input.value = String(initialQuery);
        scheduleSearch(current);
      }
      return;
    }
    const mask = document.createElement("div");
    mask.className = "gs-mask";
    mask.dataset.aiOverlay = "1";
    const panel = document.createElement("div");
    panel.className = "gs-panel";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-label", "全局搜索");
    panel.innerHTML =
      '<div class="gs-head">' + icon("search") +
      '<input class="gs-input" type="search" placeholder="搜索模型、资源、工作流、下载记录与标签…" ' +
      'aria-label="全局搜索" autocomplete="off" spellcheck="false"/>' +
      '<button type="button" class="gs-save" hidden>' + escText(tr("search.save", "保存搜索")) + "</button>" +
      '<button type="button" class="gs-close" aria-label="关闭全局搜索">Esc</button></div>' +
      '<div class="gs-body" role="listbox" aria-label="搜索结果"></div>' +
      '<div class="gs-foot"><span><kbd>↑</kbd><kbd>↓</kbd> 选择</span><span><kbd>Enter</kbd> 打开</span>' +
      '<span><kbd>Esc</kbd> 关闭</span><span class="gs-summary" role="status" aria-live="polite"></span></div>';
    mask.appendChild(panel);
    const st = {
      mask, panel,
      input: panel.querySelector(".gs-input"),
      body: panel.querySelector(".gs-body"),
      summary: panel.querySelector(".gs-summary"),
      items: [], groups: [], saved: [], recent: [], offset: 0, query: "",
      selected: 0, req: 0, timer: 0, aiOff: null,
      openedAt: Date.now(),
    };
    st.onDocKey = (e) => {
      if (e.key === "Escape" && !e.defaultPrevented) {
        e.preventDefault();
        close();
      }
    };
    document.addEventListener("keydown", st.onDocKey);
    current = st;
    document.body.appendChild(mask);
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("global_search", close,
        { group: "dialogs", kind: "info", title: "全局搜索", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    panel.addEventListener("click", (e) => {
      const closeBtn = e.target.closest(".gs-close");
      if (closeBtn) { close(); return; }
      const saveBtn = e.target.closest(".gs-save");
      if (saveBtn) { saveCurrent(st); return; }
      const syntax = e.target.closest("[data-gs-syntax]");
      if (syntax) {
        const token = String(syntax.dataset.gsSyntax || "");
        const value = st.input.value;
        const glue = value && !/\s$/.test(value) ? " " : "";
        st.input.value = value + glue + token;
        st.input.focus();
        scheduleSearch(st);
        return;
      }
      const savedRun = e.target.closest("[data-gs-saved-run]");
      if (savedRun) {
        const row = (st.saved || []).find((item) => String(item.id) === savedRun.dataset.gsSavedRun);
        if (row) {
          st.input.value = String(row.query || "");
          st.input.focus();
          scheduleSearch(st);
        }
        return;
      }
      const recent = e.target.closest("[data-gs-recent]");
      if (recent) {
        st.input.value = String(recent.dataset.gsRecent || "");
        st.input.focus();
        scheduleSearch(st);
        return;
      }
      const recentClear = e.target.closest("[data-gs-recent-clear]");
      if (recentClear) {
        api.call("recent_searches_clear").then(() => { st.recent = []; renderIdle(st); loadSaved(st); });
        return;
      }
      const savedRename = e.target.closest("[data-gs-saved-rename]");
      if (savedRename) {
        const row = (st.saved || []).find((item) => String(item.id) === savedRename.dataset.gsSavedRename);
        const name = window.prompt(tr("search.rename", "重命名"), (row && row.name) || "");
        if (name != null && String(name).trim()) {
          api.call("saved_search_rename", savedRename.dataset.gsSavedRename, String(name).trim())
            .then((raw) => {
              const data = asJson(raw);
              if (data && data.ok) loadSaved(st);
              else setStatus((data && data.msg) || tr("search.saveFailed", "保存搜索失败"));
            });
        }
        return;
      }
      const savedDel = e.target.closest("[data-gs-saved-del]");
      if (savedDel) { deleteSaved(st, savedDel.dataset.gsSavedDel); return; }
      const more = e.target.closest("[data-gs-more]");
      if (more && st.query) { search(st, st.query, true); return; }
      const hit = e.target.closest(".gs-item");
      if (hit) activate(st, Number(hit.dataset.gsIdx));
    });
    st.input.addEventListener("input", () => {
      const save = panel.querySelector(".gs-save");
      if (save) save.hidden = !st.input.value.trim();
      scheduleSearch(st);
    });
    st.input.addEventListener("keydown", (e) => onKeydown(st, e));
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); close(); }
    });
    if (initialQuery) {
      st.input.value = String(initialQuery);
      scheduleSearch(st);
    } else {
      renderIdle(st);
      loadSaved(st);
      loadRecent(st);
    }
    try { st.input.focus(); } catch (_) { }
  }

  document.addEventListener("keydown", (e) => {
    if (e.repeat || e.altKey) return;
    if ((e.ctrlKey || e.metaKey) && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      open();
    }
  }, true);

  const button = document.getElementById("globalSearchBtn");
  if (button) button.addEventListener("click", () => open());

  window.CftGlobalSearch = { open, close };
})();
