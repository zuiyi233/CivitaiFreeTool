/* ComfyUI 队列与设备状态：只读 /queue + /system_stats；不取消、不清队列、不重跑。 */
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
  const tr = (key, fallback) => {
    const value = window.CFTI18n && typeof window.CFTI18n.t === "function"
      ? window.CFTI18n.t(key) : "";
    return value && value !== key ? value : (fallback || key);
  };

  let current = null;

  function trapFocus(dlg, event) {
    if (event.key !== "Tab") return;
    const nodes = Array.from(dlg.querySelectorAll(
      'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'))
      .filter((node) => node.offsetParent !== null);
    if (!nodes.length) return;
    const first = nodes[0], last = nodes[nodes.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault(); first.focus();
    }
  }

  function close() {
    const st = current;
    if (!st) return;
    current = null;
    try { if (st.aiOff) st.aiOff(); } catch (_) { }
    if (st.mask && st.mask.parentNode) st.mask.remove();
    if (st.dlg && st.dlg.parentNode) st.dlg.remove();
  }

  function bytes(value) {
    if (value == null) return "未知";
    const n = Number(value);
    if (!isFinite(n) || n < 0) return "未知";
    if (n >= 1024 ** 4) return (n / 1024 ** 4).toFixed(2) + " TB";
    if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(1) + " GB";
    if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(0) + " MB";
    return Math.round(n) + " B";
  }

  function barHtml(used, total) {
    if (used == null || total == null || total <= 0) {
      return '<div class="cs-bar"><span class="cs-bar-fill" style="width:0"></span></div>' +
        '<div class="appst-dim">' + escText((used == null && total == null) ? "占用未知" :
          ("已用 " + bytes(used) + " / " + bytes(total))) + "</div>";
    }
    const ratio = Math.max(0, Math.min(1, used / total));
    const cls = ratio >= 0.92 ? " bad" : (ratio >= 0.75 ? " warn" : "");
    return '<div class="cs-bar"><span class="cs-bar-fill' + cls + '" style="width:' +
      (ratio * 100).toFixed(1) + '%"></span></div>' +
      '<div class="appst-dim">已用 ' + escText(bytes(used)) + " / " + escText(bytes(total)) +
      " · " + (ratio * 100).toFixed(0) + "%</div>";
  }

  function deviceHtml(device) {
    const label = device.name || ("设备 " + (device.index == null ? "?" : device.index));
    const vramTotal = device.vram_total == null ? null : num(device.vram_total);
    const vramFree = device.vram_free == null ? null : num(device.vram_free);
    const used = vramTotal != null && vramFree != null ? Math.max(0, vramTotal - vramFree) : null;
    return '<div class="cs-device"><div class="cs-device-head"><span class="cs-device-name">' +
      escText(label) + '</span><span class="appst-dim">' +
      escText(device.type || "设备") + (device.index == null ? "" : " #" + device.index) +
      "</span></div>" + barHtml(used, vramTotal) + "</div>";
  }

  function queueItemHtml(item, running) {
    return '<div class="cs-item"><div class="cs-item-head"><div><span class="appst-badge ' +
      (running ? "ok" : "dim") + '">' + (running ? "运行中" : "排队中") + "</span> <strong>#" +
      escText(String(item.id || "").slice(0, 12)) + "</strong></div><span class=\"appst-dim\">" +
      (item.number == null ? "" : "序号 " + item.number + " · ") +
      num(item.nodes) + " 个节点" +
      (item.outputs == null ? "" : " · 输出 " + num(item.outputs)) + "</span></div>" +
      (list(item.models).length ? '<div class="cs-chips">' +
        list(item.models).map((model) => '<span class="cs-chip">' + escText(model) + "</span>").join("") +
        "</div>" : "") + "</div>";
  }

  function summaryHtml(st) {
    const data = st.data;
    if (!data) return "";
    if (!data.ok || data.reachable === false) {
      return '<div class="appst-error">' + escText(data.msg || "ComfyUI 未连接") + "</div>" +
        '<div class="appst-dim">只读请求 /queue 与 /system_stats；不会自动重试、不会提交或取消任务。' +
        "启动 ComfyUI 后可点「刷新」。</div>";
    }
    const queue = data.queue || {};
    const stats = data.stats || {};
    const system = stats.system || {};
    const counts = queue.counts || {};
    const devices = list(stats.devices);
    const errors = data.errors || {};
    return '<div class="appst-summary">' +
        '<span class="appst-stat ok">运行中 <b>' + num(counts.running) + "</b></span>" +
        '<span class="appst-stat">排队中 <b>' + num(counts.pending) + "</b></span>" +
        '<span class="appst-stat">设备 <b>' + num(devices.length) + "</b></span>" +
      "</div>" +
      '<div class="appst-dim">ComfyUI：' + escText(data.url || "未配置") +
        " · 版本 " + escText(system.comfyui_version || "未知") +
        " · Python " + escText(system.python_version || "未知") + "</div>" +
      (Object.keys(errors).length ? '<div class="appst-warn">' +
        Object.keys(errors).map((key) => escText((key === "queue" ? "队列" : "设备状态") +
          "读取失败：" + errors[key])).join("<br/>") + "</div>" : "") +
      (list(data.warnings).length ? '<div class="appst-warn">' +
        list(data.warnings).map(escText).join("<br/>") + "</div>" : "") +
      (system.ram_total != null || system.ram_free != null
        ? '<div class="cs-device"><div class="cs-device-head"><span class="cs-device-name">系统内存</span></div>' +
          barHtml(system.ram_total != null && system.ram_free != null
            ? Math.max(0, num(system.ram_total) - num(system.ram_free)) : null,
            system.ram_total == null ? null : num(system.ram_total)) + "</div>"
        : "") +
      (devices.length ? devices.map(deviceHtml).join("")
        : '<div class="appst-note">没有读到设备显存信息。</div>');
  }

  function queueHtml(st) {
    const data = st.data || {};
    if (!data.ok || data.reachable === false) return "";
    const queue = data.queue || {};
    const running = list(queue.running);
    const pending = list(queue.pending);
    if (!running.length && !pending.length) {
      return '<div class="appst-note">当前队列为空：ComfyUI 没有运行中或排队中的任务。</div>';
    }
    return '<div class="cs-queue">' +
      (running.length ? '<div class="cs-queue-title">运行中</div>' +
        running.map((item) => queueItemHtml(item, true)).join("") : "") +
      (pending.length ? '<div class="cs-queue-title">排队中</div>' +
        pending.map((item) => queueItemHtml(item, false)).join("") : "") +
      '<div class="cs-note">本面板只读：不提供取消、清队列、重跑或提交。需要操作请到 ComfyUI 界面。</div>' +
      "</div>";
  }

  function logsHtml(st) {
    if (!st.showLogs) return "";
    if (!st.logs) return '<div class="cs-logs-wrap appst-dim">…</div>';
    if (!st.logs.ok) {
      return '<div class="cs-logs-wrap appst-error">' +
        escText(st.logs.msg || tr("comfyService.logsFailed", "Could not read logs")) + "</div>";
    }
    const lines = list(st.logs.lines);
    return '<div class="cs-logs-wrap"><div class="appst-dim">' +
      escText(st.logs.path || "") + "</div>" +
      (lines.length ? '<pre class="cs-logs">' + escText(lines.join("\n")) + "</pre>" :
        '<div class="appst-note">' + escText(tr("comfyService.logsEmpty", "No log output")) +
        "</div>") + "</div>";
  }

  function serviceHtml(st) {
    const svc = st.service;
    if (!svc) return "";
    if (!svc.root_found) {
      return '<div class="appst-warn">' + escText(tr("comfyService.rootMissing",
        "没有找到 ComfyUI 根目录；请先在设置里填写 ComfyUI 根目录或 models 根目录")) + "</div>";
    }
    const managed = svc.managed ? tr("comfyService.managed", "本应用启动") :
      (svc.reachable ? tr("comfyService.external", "已在运行（非本应用启动）") :
        tr("comfyService.stopped", "未运行"));
    return '<div class="appst-row"><span class="appst-name">' + escText(svc.root) +
      "<small>" + escText(svc.python || "") + "</small></span>" +
      '<span class="appst-badge ' + (svc.reachable ? "ok" : "dim") + '">' +
      escText(managed) + "</span></div>" +
      '<div class="appst-dim">' + escText(svc.url) + " · " +
      escText(tr("comfyService.port", "端口 {port}")).replace("{port}", String(svc.port)) +
      (svc.port_open ? " · " + escText(tr("comfyService.portBusy", "端口已被占用")) : "") + "</div>" +
      (st.serviceMessage ? '<div class="appst-message">' + escText(st.serviceMessage) + "</div>" : "");
  }

  function render() {
    const st = current;
    if (!st) return;
    st.dlg.innerHTML =
      '<div class="rd-title appst-head"><span>ComfyUI 运行状态</span>' +
        '<button class="icon-btn appst-close" type="button" aria-label="关闭">' +
        '<svg class="ic" viewBox="0 0 24 24"><use href="#i-x"/></svg></button></div>' +
      '<p class="appst-lead">只读读取本机 ComfyUI 的 /queue 与 /system_stats：运行中/排队中的任务、' +
        "模型、节点数与设备显存/内存。不会取消任务、不会清队列，也不执行任何节点。</p>" +
      '<div class="appst-body">' + (st.error
        ? '<div class="appst-error">' + escText(st.error) + "</div>"
        : summaryHtml(st) + serviceHtml(st) + queueHtml(st) + logsHtml(st)) +
      "</div>" +
      (st.message ? '<div class="appst-message">' + escText(st.message) + "</div>" : "") +
      '<div class="rd-actions">' +
        '<button class="btn" type="button" data-cs-act="start"' +
        (st.busy || !st.service || !st.service.root_found || st.service.port_open ? " disabled" : "") +
        ">" + escText(st.confirmStart ? tr("comfyService.confirmStart", "再次点击确认启动")
          : tr("comfyService.start", "启动 ComfyUI")) + "</button>" +
        '<button class="btn btn-danger" type="button" data-cs-act="stop"' +
        (st.busy || !st.service || !st.service.managed ? " disabled" : "") + ">" +
        escText(st.confirmStop ? tr("comfyService.confirmStop", "再次点击确认停止")
          : tr("comfyService.stop", "停止 ComfyUI")) + "</button>" +
        '<button class="btn" type="button" data-cs-act="logs">' +
        escText(st.showLogs ? tr("comfyService.hideLogs", "Hide logs")
          : tr("comfyService.logs", "View logs")) + "</button>" +
        '<button class="btn" type="button" data-cs-act="refresh"' +
        (st.busy ? " disabled" : "") + ">" + escText(tr("comfyService.refresh", "刷新")) + "</button>" +
        '<button class="btn appst-close" type="button">' + escText(tr("comfyService.close", "关闭")) + "</button></div>";
    bind();
  }

  function bind() {
    const st = current;
    if (!st) return;
    const refresh = st.dlg.querySelector('[data-cs-act="refresh"]');
    if (refresh) refresh.addEventListener("click", () => load(st));
    const start = st.dlg.querySelector('[data-cs-act="start"]');
    if (start) start.addEventListener("click", () => serviceAction(st, "start"));
    const stop = st.dlg.querySelector('[data-cs-act="stop"]');
    if (stop) stop.addEventListener("click", () => serviceAction(st, "stop"));
    const logs = st.dlg.querySelector('[data-cs-act="logs"]');
    if (logs) logs.addEventListener("click", () => {
      if (st.showLogs) {
        st.showLogs = false;
        st.logs = null;
        render();
      } else {
        loadLogs(st);
      }
    });
    st.dlg.querySelectorAll(".appst-close").forEach((el) => el.addEventListener("click", close));
  }

  async function load(st) {
    if (!st || current !== st) return;
    st.busy = true;
    st.error = "";
    st.message = "";
    render();
    try {
      const raw = asJson(await api.call("comfy_status"));
      if (current !== st) return;
      st.data = raw;
      if (!raw.ok) st.error = "";
      try {
        st.service = asJson(await api.call("comfy_service_status"));
      } catch (_) {
        st.service = null;
      }
    } catch (e) {
      if (current !== st) return;
      st.data = null;
      st.error = "读取 ComfyUI 状态失败：" + String((e && e.message) || e);
    }
    st.busy = false;
    render();
    if (st.showLogs) loadLogs(st);
  }

  async function loadLogs(st) {
    if (!st || current !== st) return;
    st.showLogs = true;
    st.logs = null;
    render();
    let data = {};
    try { data = asJson(await api.call("comfy_service_logs", 200)); }
    catch (e) { data = { ok: false, msg: String((e && e.message) || e) }; }
    if (current !== st) return;
    st.logs = data;
    render();
  }

  async function serviceAction(st, action) {
    if (!st || current !== st) return;
    if (action === "start" && !st.confirmStart) {
      st.confirmStart = true;
      st.serviceMessage = tr("comfyService.confirmStart", "再次点击确认启动");
      render();
      return;
    }
    if (action === "stop" && !st.confirmStop) {
      st.confirmStop = true;
      st.serviceMessage = tr("comfyService.confirmStop", "再次点击确认停止");
      render();
      return;
    }
    st.busy = true;
    st.confirmStart = false;
    st.confirmStop = false;
    st.serviceMessage = action === "start"
      ? tr("comfyService.starting", "正在启动 ComfyUI…")
      : tr("comfyService.stopping", "正在停止 ComfyUI…");
    render();
    try {
      const raw = asJson(await api.call(action === "start" ? "comfy_service_start"
        : "comfy_service_stop", true));
      if (current !== st) return;
      st.busy = false;
      st.serviceMessage = raw.ok
        ? tr(action === "start" ? "comfyService.started" : "comfyService.stopped",
          action === "start" ? "ComfyUI 已启动" : "ComfyUI 已停止")
        : (raw.msg || tr("comfyService.failed", "操作失败"));
    } catch (e) {
      if (current !== st) return;
      st.busy = false;
      st.serviceMessage = String((e && e.message) || e);
    }
    await load(st);
  }

  function open() {
    close();
    const mask = document.createElement("div");
    mask.className = "rd-mask";
    const dlg = document.createElement("div");
    dlg.className = "rename-dialog appst-dialog cs-dialog";
    dlg.setAttribute("role", "dialog");
    dlg.setAttribute("aria-modal", "true");
    dlg.setAttribute("aria-label", "ComfyUI 运行状态");
    const st = { mask, dlg, data: null, service: null, serviceMessage: "",
      confirmStart: false, confirmStop: false,
      showLogs: false, logs: null,
      error: "", busy: false, message: "", aiOff: null };
    current = st;
    document.body.appendChild(mask);
    document.body.appendChild(dlg);
    mask.dataset.aiOverlay = "1";
    const openedAt = Date.now();
    st.aiOff = window.CftOverlays
      ? window.CftOverlays.register("comfy_status", close,
        { group: "dialogs", kind: "info", title: "ComfyUI 运行状态", el: mask })
      : null;
    mask.addEventListener("click", (e) => {
      if (e.target === mask && Date.now() - openedAt > 250) close();
    });
    dlg.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
      else trapFocus(dlg, e);
    });
    render();
    load(st);
  }

  window.CftComfyStatus = { open, close };
})();
