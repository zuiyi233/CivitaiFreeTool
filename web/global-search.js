/* 全局检索命令面板：只读跨库搜索，动作只跳到现有页面。 */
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
  const GROUP_META = {
    models: { label: "模型", icon: "layers" },
    media: { label: "资源", icon: "image" },
    workflows: { label: "工作流", icon: "workflow" },
    downloads: { label: "下载", icon: "download" },
    tags: { label: "标签", icon: "tag" },
  };
  const MATCH_LABEL = { name: "名称", path: "路径", model: "模型", tag: "标签" };
  const DEBOUNCE_MS = 140;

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
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
  }

  function hintHtml() {
    return '<div class="gs-state"><b>跨库搜索</b>' +
      '<span>输入模型名、文件名、路径、提示词片段、标签或下载记录；结果只读，不会打开或修改文件。</span>' +
      '<span class="gs-state-tip">试试：模型名 · 工作流文件名 · <kbd>Ctrl K</kbd> 随时呼出</span></div>';
  }

  function renderIdle(st) {
    st.items = [];
    st.selected = 0;
    st.body.innerHTML = hintHtml();
    st.summary.textContent = "";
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
    const groups = Array.isArray(data.groups) ? data.groups : [];
    for (const group of groups) {
      for (const item of (Array.isArray(group.items) ? group.items : [])) {
        st.items.push(Object.assign({ kind: group.kind }, item));
      }
    }
    st.selected = 0;
    const warnings = (Array.isArray(data.warnings) ? data.warnings : [])
      .map((text) => '<div class="gs-warn">' + escText(text) + "</div>").join("");
    if (!st.items.length) {
      st.body.innerHTML = warnings || '<div class="gs-state"><b>没有匹配结果</b><span>换个关键词试试；工作流与资源库需要先扫描过一次。</span></div>';
      st.summary.textContent = "0 条";
      return;
    }
    let index = 0;
    let html = warnings;
    for (const group of groups) {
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
    st.body.innerHTML = html;
    st.summary.textContent = "共 " + st.items.length + " 条" + (data.truncated ? "（已截断）" : "");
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

  async function search(st, query) {
    const req = ++st.req;
    renderLoading(st);
    let data = {};
    try {
      data = asJson(await api.call("global_search", query, null, 20));
    } catch (e) {
      if (req !== st.req) return;
      renderError(st, String((e && e.message) || e));
      return;
    }
    if (req !== st.req || current !== st) return;
    if (!data || data.ok === false) {
      renderError(st, (data && data.msg) || "未知错误");
      return;
    }
    renderResults(st, data);
  }

  function scheduleSearch(st) {
    st.req++;
    if (st.timer) clearTimeout(st.timer);
    const query = st.input.value.trim();
    if (!query) { renderIdle(st); return; }
    st.timer = setTimeout(() => { search(st, query); }, DEBOUNCE_MS);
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
      items: [], selected: 0, req: 0, timer: 0, aiOff: null,
      openedAt: Date.now(),
    };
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
      const hit = e.target.closest(".gs-item");
      if (hit) activate(st, Number(hit.dataset.gsIdx));
    });
    st.input.addEventListener("input", () => scheduleSearch(st));
    st.input.addEventListener("keydown", (e) => onKeydown(st, e));
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); close(); }
    });
    if (initialQuery) {
      st.input.value = String(initialQuery);
      scheduleSearch(st);
    } else {
      renderIdle(st);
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
