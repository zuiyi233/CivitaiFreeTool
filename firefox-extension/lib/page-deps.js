/* C 站页面 → 依赖引用（纯逻辑，不发请求、不读页面正文）。
 * 只接受 civitai.com / civitai.red 的模型页与图片页，输出最多 40 个引用。
 */
(function (root) {
  const MAX_REFS = 40;
  const MAX_PAGES = 50;
  const MAX_BATCH_REFS = 200;
  const HOST_RE = /^(www\.)?civitai\.(red|com)$/i;
  const WEIGHT_SUFFIX = /\.(safetensors|ckpt|pt|pth|gguf|bin|onnx|sft)$/i;

  function cleanTitle(s) {
    return String(s || '').replace(/\s*\|\s*Civitai\s*$/i, '').replace(/^Civitai\s*\|\s*/i, '').trim();
  }
  function nameOf(value) {
    const s = String(value || '').replace(/\\/g, '/').trim();
    return s.split('/').pop() || '';
  }
  function positiveId(value) {
    const s = String(value == null ? '' : value).trim();
    return /^[1-9]\d{0,19}$/.test(s) ? s : '';
  }
  function sha(value) {
    const s = String(value || '').trim().toUpperCase();
    return /^[0-9A-F]{8,128}$/.test(s) ? s : '';
  }
  function safeUrl(raw) {
    try {
      const u = new URL(raw);
      if (!['http:', 'https:'].includes(u.protocol) || !HOST_RE.test(u.hostname) || u.port || u.username || u.password) return null;
      return u;
    } catch (_) { return null; }
  }

  function classify(raw) {
    const u = safeUrl(raw);
    if (!u) return { kind: 'other', url: '' };
    const path = u.pathname;
    const model = path.match(/^\/(?:api\/download\/)?models\/([1-9]\d*)(?:\/[^?#]*)?$/i);
    if (model) {
      const version = u.searchParams.getAll('modelVersionId');
      const file = u.searchParams.getAll('fileId');
      const versionId = version.length === 1 && positiveId(version[0]) ? version[0] : '';
      const fileId = file.length === 1 && positiveId(file[0]) ? file[0] : '';
      return {
        kind: 'model', modelId: model[1], versionId, fileId,
        url: u.origin + u.pathname + (versionId ? '?modelVersionId=' + versionId + (fileId ? '&fileId=' + fileId : '') : ''),
        site: u.hostname,
      };
    }
    const image = path.match(/^\/images\/([1-9]\d*)\/?$/i);
    if (image) {
      return { kind: 'image', imageId: image[1], url: u.origin + '/images/' + image[1], site: u.hostname };
    }
    return { kind: 'other', url: u.origin + u.pathname, site: u.hostname };
  }

  function refKey(ref) {
    if (ref.modelVersionId) return 'v:' + ref.modelVersionId;
    if (ref.modelId) return 'm:' + ref.modelId;
    return 'n:' + String(ref.name || '').toLowerCase();
  }

  function normalizeRefs(refs) {
    const out = [], seen = new Set();
    for (const raw of Array.isArray(refs) ? refs : []) {
      if (!raw || typeof raw !== 'object') continue;
      const ref = {};
      const name = nameOf(raw.name || raw.filename || '');
      const modelId = positiveId(raw.modelId ?? raw.model_id);
      const versionId = positiveId(raw.modelVersionId ?? raw.versionId ?? raw.model_version_id ?? raw.version_id);
      if (name) ref.name = name;
      if (modelId) ref.modelId = modelId;
      if (versionId) ref.modelVersionId = versionId;
      const type = String(raw.type || raw.modelType || '').trim().slice(0, 80);
      if (type) ref.type = type;
      const base = String(raw.baseModel || raw.base_model || '').trim().slice(0, 120);
      if (base) ref.baseModel = base;
      const hash = sha(raw.sha256 || raw.hash);
      if (hash) ref.sha256 = hash;
      if (!ref.name && !ref.modelId && !ref.modelVersionId) continue;
      const key = refKey(ref);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(ref);
      if (out.length >= MAX_REFS) break;
    }
    return out;
  }

  function modelRefs(link, title) {
    if (!link || link.kind !== 'model') return [];
    const ref = { name: cleanTitle(title) || ('Civitai 模型 ' + link.modelId), modelId: link.modelId };
    if (link.versionId) ref.modelVersionId = link.versionId;
    return normalizeRefs([ref]);
  }

  function imageRefs(core) {
    if (!core || typeof core !== 'object') return [];
    const flat = Array.isArray(core.resources) ? core.resources.filter((r) => r && typeof r === 'object') : [];
    const civ = Array.isArray(core.civitaiResources) ? core.civitaiResources.filter((r) => r && typeof r === 'object') : [];
    const refs = [];
    if (civ.length) {
      // 公开 API 的 resources 只有名字/类型，civitaiResources 才有版本 ID。按类型尽量配对，
      // 配不上就保留无名字的版本引用——ID 优先，绝不把别的资源名硬塞进来。
      const buckets = new Map();
      for (const r of flat) {
        const type = String(r.type || '').toUpperCase();
        if (!buckets.has(type)) buckets.set(type, []);
        buckets.get(type).push(r);
      }
      for (const r of civ) {
        const versionId = positiveId(r.modelVersionId ?? r.versionId);
        const modelId = positiveId(r.modelId);
        const type = String(r.type || '').toUpperCase();
        const bucket = buckets.get(type) || [];
        const named = bucket.shift() || null;
        const ref = {};
        if (named) {
          const name = nameOf(named.name);
          if (name) ref.name = name;
          const hash = sha(named.hash);
          if (hash) ref.sha256 = hash;
        }
        if (modelId) ref.modelId = modelId;
        if (versionId) ref.modelVersionId = versionId;
        if (type) ref.type = type;
        refs.push(ref);
      }
      for (const bucket of buckets.values()) {
        for (const r of bucket) {
          const name = nameOf(r.name);
          if (name) refs.push({ name, type: String(r.type || '').toUpperCase() || undefined });
        }
      }
    } else {
      for (const r of flat) {
        const name = nameOf(r.name);
        if (name) refs.push({ name, type: String(r.type || '').toUpperCase() || undefined, sha256: sha(r.hash) || undefined });
      }
      for (const id of Array.isArray(core.modelVersionIds) ? core.modelVersionIds : []) {
        const versionId = positiveId(id);
        if (versionId) refs.push({ modelVersionId: versionId });
      }
    }
    return normalizeRefs(refs);
  }

  function hasWeights(refs) {
    return (Array.isArray(refs) ? refs : []).some((r) => r && r.name && WEIGHT_SUFFIX.test(r.name));
  }

  /* 标签页清单 → 最多 50 个 C 站模型/图片页；去重、丢站外页，不读正文。 */
  function batchPages(rawPages) {
    const pages = [], seen = new Set();
    let skipped = 0, duplicates = 0, dropped = 0;
    for (const raw of Array.isArray(rawPages) ? rawPages : []) {
      if (!raw || typeof raw !== 'object') { skipped++; continue; }
      const page = classify(raw.url);
      if (page.kind !== 'model' && page.kind !== 'image') { skipped++; continue; }
      const key = page.url.toLowerCase();
      if (seen.has(key)) { duplicates++; continue; }
      seen.add(key);
      if (pages.length >= MAX_PAGES) { dropped++; continue; }
      pages.push({
        url: page.url,
        title: cleanTitle(raw.title) || (page.kind === 'image' ? 'Civitai 图片 #' + page.imageId : 'Civitai 模型 #' + page.modelId),
        kind: page.kind,
        site: page.site,
      });
    }
    return { pages, skipped, duplicates, dropped };
  }

  /* 各页 refs → 跨页去重后的批次；页面顺序与每页明细保留。 */
  function mergeBatch(entries, meta) {
    const stats = meta || {};
    const pages = [], merged = [], seen = new Set(), warnings = [];
    let truncated = false;
    for (const raw of Array.isArray(entries) ? entries : []) {
      if (!raw || typeof raw !== 'object') continue;
      const refs = normalizeRefs(raw.refs || []);
      const pageWarnings = (Array.isArray(raw.warnings) ? raw.warnings : []).map((w) => String(w || '').slice(0, 300)).filter(Boolean);
      pages.push({
        url: String(raw.url || ''), title: cleanTitle(raw.title) || 'C站页面',
        kind: raw.kind === 'image' ? 'image' : 'model',
        refs, warnings: pageWarnings,
      });
      pageWarnings.forEach((w) => { if (!warnings.includes(w)) warnings.push(w); });
      for (const ref of refs) {
        const key = refKey(ref);
        if (seen.has(key)) continue;
        seen.add(key);
        if (merged.length >= MAX_BATCH_REFS) { truncated = true; continue; }
        merged.push(ref);
      }
    }
    if (stats.skipped) warnings.push('已跳过 ' + Number(stats.skipped) + ' 个非 C 站或无效标签页');
    if (stats.dropped) warnings.push('标签页超过 ' + MAX_PAGES + ' 个，已只处理前 ' + MAX_PAGES + ' 个');
    if (truncated) warnings.push('引用超过 ' + MAX_BATCH_REFS + ' 条，已截断');
    return {
      ok: true, pages, refs: merged, warnings,
      summary: {
        pages: pages.length, refs: merged.length,
        skipped: Number(stats.skipped || 0), duplicates: Number(stats.duplicates || 0),
        dropped: Number(stats.dropped || 0), truncated,
      },
    };
  }

  async function mapLimit(items, limit, fn) {
    const list = Array.isArray(items) ? items : [];
    const out = new Array(list.length);
    let next = 0;
    const run = async () => {
      while (next < list.length) {
        const i = next++;
        out[i] = await fn(list[i], i);
      }
    };
    await Promise.all(Array.from({ length: Math.min(Math.max(1, limit || 1), list.length) }, run));
    return out;
  }

  root.CftPageDeps = {
    classify, modelRefs, imageRefs, normalizeRefs, cleanTitle, hasWeights,
    batchPages, mergeBatch, mapLimit, refKey,
    MAX_REFS, MAX_PAGES, MAX_BATCH_REFS,
  };
})(globalThis);
