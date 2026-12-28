// 批量试跑纯逻辑（无 DOM 依赖，node 测试直接 import）：
// 网格分组（基线置顶）、进度、家族推断、状态/标记文案、在线节点摘要。

export function groupRows(jobs) {
  const rows = [];
  const byKey = new Map();
  for (const job of jobs || []) {
    if (!job) continue;
    const key = String(job.lora_key || "");
    let row = byKey.get(key);
    if (!row) {
      row = { lora_key: key, lora_name: job.lora_name || "", cells: {}, mark: job.mark || "" };
      byKey.set(key, row);
      rows.push(row);
    }
    row.cells[job.prompt_key] = job;
    if (job.mark) row.mark = job.mark;
  }
  rows.sort((a, b) => {
    const ab = a.lora_key === "__baseline__" ? 0 : 1;
    const bb = b.lora_key === "__baseline__" ? 0 : 1;
    return ab - bb;
  });
  return rows;
}

export function progressOf(run) {
  const p = (run && run.progress) || {};
  const total = Number(p.total || 0);
  const done = Number(p.done || 0);
  const failed = Number(p.failed || 0);
  const skipped = Number(p.skipped || 0);
  const active = Number(p.active || 0);
  const finished = done + failed + skipped;
  return {
    total, done, failed, skipped, active,
    pct: total ? Math.round((finished / total) * 100) : 0,
  };
}

export function inferTemplate(items, templates) {
  const counts = new Map();
  for (const it of items || []) {
    const base = String((it && it.base) || "").toLowerCase();
    if (!base) continue;
    for (const t of templates || []) {
      if (!t || !t.supported) continue;
      const hit = (t.base_models || []).some((m) => base.includes(String(m).toLowerCase()));
      if (hit) {
        counts.set(t.id, (counts.get(t.id) || 0) + 1);
        break;
      }
    }
  }
  let best = "";
  let n = 0;
  for (const [id, c] of counts) {
    if (c > n) { best = id; n = c; }
  }
  return best;
}

export function statusLabel(status) {
  return ({
    pending: "排队中", leased: "已分配", running: "生成中",
    done: "完成", failed: "失败", skipped: "已取消",
  })[status] || status || "";
}

export function markLabel(mark) {
  return ({ keep: "保留", drop: "淘汰", maybe: "待定" })[mark] || "未标记";
}

export function nodeSummary(nodes) {
  return (nodes || [])
    .filter((n) => n && n.online)
    .map((n) => `${n.name || n.node_id}${n.gpu ? " · " + n.gpu : ""}`);
}

export function runStatusLabel(status) {
  return ({
    running: "进行中", paused: "已暂停", cancelled: "已取消", done: "已完成",
  })[status] || status || "";
}

export function profileSummary(profile, job) {
  const p = profile || {};
  const trigger = String((job && job.trigger) || p.trigger || "").trim();
  const strength = job && job.strength != null ? job.strength : p.strength;
  const parts = [];
  if (trigger) parts.push(`触发词：${trigger.length > 28 ? trigger.slice(0, 28) + "…" : trigger}`);
  if (strength != null && strength !== "") parts.push(`强度 ${strength}`);
  if (p.prompt_mode && p.prompt_mode !== "family") {
    parts.push({ tags: "标签式", natural: "自然语言", custom: "自定义提示词" }[p.prompt_mode] || p.prompt_mode);
  }
  return parts.join(" · ");
}
