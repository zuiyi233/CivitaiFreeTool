/* 依赖配方：导出 JSON/Markdown，导入后只打开依赖面板。
 * 不联网、不下载、不写本机路径；保存走系统对话框，浏览器模式退化为下载。 */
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
  let current = null;

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function copyText(value) {
    if (typeof window.__copyText === "function") return window.__copyText(String(value || ""));
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(String(value || "")).then(() => true).catch(() => false);
    }
    return Promise.resolve(false);
  }

  function browserDownload(text, filename, fmt) {
    const blob = new Blob([String(text || "")], {
      type: fmt === "md" ? "text/markdown;charset=utf-8" : "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || ("cft-recipe." + (fmt === "md" ? "md" : "json"));
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  async function saveText(st, fmt) {
    if (!st.data) return;
    const text = fmt === "md" ? st.data.markdown : st.data.json;
    const filename = fmt === "md" ? st.data.md_filename : st.data.json_filename;
    st.message = "正在保存…";
    render();
    try {
      const r = asJson(await api.call("save_recipe_file", text, filename || "", fmt));
      if (r.ok) {
        st.message = r.msg || "配方已保存";
        render();
        say(st.message);
        return;
      }
      if (r.canceled) {
        st.message = r.msg || "已取消保存";
        render();
        return;
      }
      if (r.browser) {
        browserDownload(text, filename, fmt);
        st.message = "浏览器模式：已交给浏览器下载";
        render();
        return;
      }
      st.message = r.msg || "保存失败";
      render();
    } catch (e) {
      // 旧后端没有 save_recipe_file 时仍让用户拿到文件，但界面要说明是浏览器下载。
      browserDownload(text, filename, fmt);
      st.message = "当前后端不支持另存为，已交给浏览器下载";
      render();
    }
  }

  function head(st) {
    return '<div class="insp-head"><div><h3>' + escText(st.title) + '</h3>' +
      '<div class="insp-sub">' + escText(st.subtitle || "") + '</div></div>' +
      '<button class="icon-btn recipe-close" type="button" aria-label="关闭">' + icon("x") + '</button></div>';
  }

  function counts(recipe) {
    const models = Array.isArray(recipe && recipe.models) ? recipe.models : [];
    const nodes = Array.isArray(recipe && recipe.nodes) ? recipe.nodes : [];
    return { models, nodes };
  }

  function modelList(models, limit) {
    if (!models.length) return '<div class="insp-note">没有模型条目。</div>';
    return '<ul class="insp-list">' + models.slice(0, limit || 20).map((m) => {
      const ids = [];
      if (m.model_id) ids.push("模型 " + m.model_id);
      if (m.version_id) ids.push("版本 " + m.version_id);
      return '<li><strong>' + escText(m.name || "未命名") + '</strong>' +
        (ids.length ? '<span class="insp-dim"> · ' + escText(ids.join(" · ")) + '</span>' : '') +
        (m.type ? '<span class="insp-dim"> · ' + escText(m.type) + '</span>' : '') + '</li>';
    }).join("") + (models.length > (limit || 20)
      ? '<li class="insp-dim">另有 ' + (models.length - (limit || 20)) + ' 个模型，完整内容见 JSON。</li>' : '') + '</ul>';
  }

  function nodeList(nodes) {
    if (!nodes.length) return "";
    return '<div class="insp-sec-h"><strong>自定义节点</strong><span class="insp-dim">' + nodes.length + ' 个类名</span></div>' +
      '<ul class="insp-list">' + nodes.slice(0, 30).map((n) => {
        const pack = n.pack || {};
        return '<li>' + escText(n.class_type || "未知节点") +
          (pack.title ? '<span class="insp-dim"> · ' + escText(pack.title) + '</span>' : '') + '</li>';
      }).join("") + (nodes.length > 30 ? '<li class="insp-dim">另有 ' + (nodes.length - 30) + ' 个节点。</li>' : '') + '</ul>';
  }

  function exportHtml(st) {
    if (st.loading) return head(st) + '<div class="insp-body"><div class="insp-note">正在生成配方…</div></div>';
    if (st.error) return head(st) + '<div class="insp-body"><div class="insp-error">' + escText(st.error) + '</div></div>' +
      '<div class="rd-actions"><button class="btn recipe-close" type="button">关闭</button></div>';
    const data = st.data || {};
    const recipe = data.recipe || {};
    const { models, nodes } = counts(recipe);
    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    const text = st.view === "md" ? (data.markdown || "") : (data.json || "");
    const source = recipe.source || {};
    return head(st) +
      '<div class="insp-body">' +
      '<div class="insp-sec">' +
      '<div class="insp-sec-h"><strong>' + escText(recipe.title || "模型依赖配方") + '</strong>' +
      '<span class="insp-badge info">版本 ' + escText(recipe.schema_version || 1) + '</span>' +
      '<span class="insp-badge">模型 ' + models.length + '</span>' +
      '<span class="insp-badge">节点 ' + nodes.length + '</span></div>' +
      (source.file ? '<div class="insp-dim">来源：' + escText(source.file) + '</div>' : '') +
      '<div class="insp-dim" style="margin-top:4px">只包含 C 站 ID、文件名、类型、哈希与节点类名；不含本机路径、API Key 或 Cookie。</div>' +
      '</div>' +
      (warnings.length ? '<div class="insp-sec"><div class="insp-sec-h"><strong>提示</strong></div><ul class="insp-list">' +
        warnings.map((w) => '<li>' + escText(w) + '</li>').join("") + '</ul></div>' : "") +
      (models.length ? '<div class="insp-sec"><div class="insp-sec-h"><strong>模型</strong><span class="insp-dim">' + models.length + ' 个</span></div>' +
        modelList(models, 12) + '</div>' : "") +
      (nodes.length ? '<div class="insp-sec">' + nodeList(nodes) + '</div>' : "") +
      '<div class="insp-sec">' +
      '<div class="insp-tabs" role="tablist" aria-label="配方预览格式">' +
      '<button class="btn' + (st.view === "json" ? " btn-primary" : "") + '" type="button" data-view="json" role="tab" aria-selected="' + (st.view === "json") + '">JSON</button>' +
      '<button class="btn' + (st.view === "md" ? " btn-primary" : "") + '" type="button" data-view="md" role="tab" aria-selected="' + (st.view === "md") + '">Markdown</button>' +
      '</div>' +
      '<pre class="insp-pre" aria-label="配方预览">' + escText(text) + '</pre></div>' +
      (st.message ? '<div class="insp-note">' + escText(st.message) + '</div>' : "") +
      '</div>' +
      '<div class="rd-actions">' +
      '<button class="btn" type="button" data-act="copy">复制 JSON</button>' +
      '<button class="btn" type="button" data-act="save-json">保存 JSON</button>' +
      '<button class="btn btn-primary" type="button" data-act="save-md">保存 Markdown</button>' +
      '<button class="btn recipe-close" type="button">关闭</button>' +
      '</div>';
  }

  function importHtml(st) {
    const parsed = st.parsed;
    const recipe = parsed && parsed.recipe ? parsed.recipe : null;
    const { models, nodes } = counts(recipe);
    const warnings = parsed && Array.isArray(parsed.warnings) ? parsed.warnings : [];
    const refs = parsed && Array.isArray(parsed.refs) ? parsed.refs : [];
    return head(st) +
      '<div class="insp-body">' +
      '<div class="insp-sec">' +
      '<div class="insp-sec-h"><strong>选择或粘贴配方</strong><span class="insp-dim">支持 JSON 与 Markdown 代码块</span></div>' +
      '<textarea class="input insp-import-text" rows="8" aria-label="粘贴配方 JSON 或 Markdown" placeholder="把配方 JSON 粘贴到这里，或从文件选择…">' + escText(st.text || "") + '</textarea>' +
      '<div class="insp-actions">' +
      '<button class="btn" type="button" data-act="choose">' + icon("upload") + '选择文件</button>' +
      '<button class="btn btn-primary" type="button" data-act="parse">解析配方</button>' +
      '<input type="file" class="insp-file-input" accept=".json,.md,.markdown,application/json,text/markdown,text/plain" aria-label="选择配方文件" hidden/>' +
      '</div>' +
      (st.filename ? '<div class="insp-dim">已读取：' + escText(st.filename) + '</div>' : "") +
      '</div>' +
      (st.busy ? '<div class="insp-note">正在解析…</div>' : "") +
      (st.error ? '<div class="insp-error">' + escText(st.error) + '</div>' : "") +
      (parsed && parsed.ok ? '<div class="insp-sec">' +
        '<div class="insp-sec-h"><strong>解析结果</strong>' +
        '<span class="insp-badge ok">模型 ' + models.length + '</span>' +
        '<span class="insp-badge">节点 ' + nodes.length + '</span>' +
        '<span class="insp-badge info">只读，不会下载</span></div>' +
        (recipe && recipe.title ? '<div class="insp-dim">' + escText(recipe.title) + '</div>' : "") +
        (models.length ? modelList(models, 20) : '<div class="insp-note">没有模型条目；仍可复制配方或查看节点。</div>') +
        (nodes.length ? nodeList(nodes) : "") +
        '</div>' : "") +
      (warnings.length ? '<div class="insp-sec"><div class="insp-sec-h"><strong>导入提示</strong></div><ul class="insp-list">' +
        warnings.map((w) => '<li>' + escText(w) + '</li>').join("") + '</ul></div>' : "") +
      '</div>' +
      '<div class="rd-actions">' +
      '<button class="btn" type="button" data-act="copy-import"' + (parsed && parsed.ok ? "" : " disabled") + '>复制 JSON</button>' +
      '<button class="btn btn-primary" type="button" data-act="to-deps"' + (refs.length ? "" : " disabled") + '>在依赖面板中查看</button>' +
      '<button class="btn recipe-close" type="button">关闭</button>' +
      '</div>';
  }

  function render() {
    const st = current;
    if (!st) return;
    const scroll = st.dlg.querySelector(".insp-body");
    const top = scroll ? scroll.scrollTop : 0;
    st.dlg.innerHTML = st.mode === "import" ? importHtml(st) : exportHtml(st);
    const body = st.dlg.querySelector(".insp-body");
    if (body) body.scrollTop = top;
  }

  function readFile(file) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result == null ? "" : fr.result));
      fr.onerror = () => reject(new Error("文件读不出来（可能被占用或没有读取权限）"));
      fr.readAsText(file, "utf-8");
    });
  }

  async function parseImport(st, text) {
    st.text = text;
    st.busy = true;
    st.error = "";
    render();
    try {
      const payload = asJson(await api.call("import_dependency_recipe", text));
      if (current !== st) return;
      st.busy = false;
      if (!payload.ok) {
        st.parsed = null;
        st.error = payload.msg || "配方无法解析";
        render();
        return;
      }
      st.parsed = payload;
      st.error = "";
      render();
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.parsed = null;
      st.error = String(e && e.message || e);
      render();
    }
  }

  function openExport(opts, loader) {
    close();
    const o = opts || {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog recipe-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", o.title || "依赖配方");
    const st = {
      mode: "export", mask, dlg, title: o.title || "依赖配方",
      subtitle: o.subtitle || "只导出 C 站 ID、文件名与节点类名；不联网、不下载。",
      view: "json", data: null, loading: true, error: "", message: "", aiOff: null,
      openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("recipe", close,
        { group: "dialogs", kind: "info", title: st.title, el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    Promise.resolve().then(loader).then((payload) => {
      if (current !== st) return;
      st.loading = false;
      const data = asJson(payload);
      if (!data.ok) {
        st.error = data.msg || "配方生成失败";
      } else {
        st.data = data;
        st.title = (data.recipe && data.recipe.title) || st.title;
      }
      render();
    }).catch((e) => {
      if (current !== st) return;
      st.loading = false;
      st.error = String(e && e.message || e);
      render();
    });
  }

  function exportRefs(opts) {
    const o = opts || {};
    openExport({
      title: o.title || "依赖配方",
      subtitle: o.subtitle || "只导出 C 站 ID、文件名与节点类名；不联网、不下载。",
    }, () => api.call("export_dependency_recipe", o.refs || [], o.title || "", o.source || {},
      o.kind || "refs", o.nodes || []));
  }

  function exportWorkflow(path, title) {
    if (!path) { say("先分析一个工作流文件"); return; }
    openExport({
      title: "工作流依赖配方",
      subtitle: "从工作流分析结果导出模型与节点；只读，不执行工作流。",
    }, () => api.call("export_workflow_recipe", path, title || ""));
  }

  function openImport(opts) {
    close();
    const o = opts || {};
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog insp-dialog recipe-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "导入依赖配方");
    const st = {
      mode: "import", mask, dlg, title: o.title || "导入依赖配方",
      subtitle: "解析出的引用只会交给依赖面板；不会自动下载或改动文件。",
      text: o.text || "", parsed: null, filename: "", busy: false, error: "", aiOff: null,
      openedAt: Date.now(),
    };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("recipe", close,
        { group: "dialogs", kind: "info", title: st.title, el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - st.openedAt > 250) close();
    });
    dlg.addEventListener("click", onClick);
    dlg.addEventListener("input", onInput);
    dlg.addEventListener("change", onChange);
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    });
    render();
    if (st.text.trim()) parseImport(st, st.text);
  }

  function onClick(e) {
    const st = current;
    if (!st) return;
    if (e.target.closest(".recipe-close")) { close(); return; }
    const view = e.target.closest("[data-view]");
    if (view && st.mode === "export") {
      st.view = view.dataset.view === "md" ? "md" : "json";
      render();
      return;
    }
    const save = e.target.closest("[data-act^='save-']");
    if (save && st.mode === "export") {
      saveText(st, save.dataset.act === "save-md" ? "md" : "json");
      return;
    }
    if (e.target.closest("[data-act='copy']") && st.mode === "export" && st.data) {
      copyText(st.data.json).then((ok) => {
        st.message = ok ? "JSON 已复制" : "复制失败，可在预览里手动选中";
        render();
        if (ok) say("JSON 已复制");
      });
      return;
    }
    if (e.target.closest("[data-act='choose']") && st.mode === "import") {
      const input = st.dlg.querySelector(".insp-file-input");
      if (input) { input.value = ""; input.click(); }
      return;
    }
    if (e.target.closest("[data-act='parse']") && st.mode === "import") {
      const ta = st.dlg.querySelector(".insp-import-text");
      const text = ta ? ta.value : st.text;
      if (!String(text || "").trim()) { st.error = "先粘贴配方或选择一个文件"; render(); return; }
      parseImport(st, text);
      return;
    }
    if (e.target.closest("[data-act='copy-import']") && st.parsed && st.parsed.ok) {
      const text = st.parsed.json || JSON.stringify(st.parsed.recipe || {}, null, 2);
      copyText(text).then((ok) => { st.error = ok ? "" : "复制失败，可手动选中"; render(); if (ok) say("配方 JSON 已复制"); });
      return;
    }
    if (e.target.closest("[data-act='to-deps']") && st.parsed && st.parsed.ok) {
      const refs = Array.isArray(st.parsed.refs) ? st.parsed.refs : [];
      if (!refs.length) return;
      if (!window.CftModelDeps) { st.error = "依赖面板未加载，请刷新页面"; render(); return; }
      const title = (st.parsed.recipe && st.parsed.recipe.title) || "导入的配方";
      close();
      window.CftModelDeps.open({ refs, title: "配方依赖 · " + title });
      return;
    }
  }

  function onInput(e) {
    const st = current;
    if (!st || st.mode !== "import") return;
    const ta = e.target.closest(".insp-import-text");
    if (ta) st.text = ta.value;
  }

  async function onChange(e) {
    const st = current;
    if (!st || st.mode !== "import") return;
    const input = e.target.closest(".insp-file-input");
    const file = input && input.files && input.files[0] ? input.files[0] : null;
    if (!file) return;
    input.value = "";
    st.filename = file.name || "";
    st.error = "";
    try {
      const text = await readFile(file);
      await parseImport(st, text);
    } catch (err) {
      if (current !== st) return;
      st.busy = false;
      st.error = String(err && err.message || err);
      render();
    }
  }

  window.CftRecipe = { exportRefs, exportWorkflow, openImport, close };
})();
