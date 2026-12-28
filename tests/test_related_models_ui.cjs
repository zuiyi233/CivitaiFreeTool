/* 关联发现面板 + 模型目录页：异步发现/取消、版本切换、入队确认/仅入队、目录分页/清理、设置导入导出。 */
const fs = require('node:fs'), http = require('node:http'), path = require('node:path'), assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const root = path.resolve(__dirname, '..'), web = path.join(root, 'web');
const source = fs.readFileSync(path.join(__dirname, 'test_ui_preferences.cjs'), 'utf8').replace(/\r\n/g, '\n');
const begin = source.indexOf('await page.addInitScript(') + 'await page.addInitScript('.length;
const end = source.indexOf('\n    });\n    const url', begin) + 6;
const init = eval('(' + source.slice(begin, end) + ')');
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const p = path.resolve(web, '.' + decodeURIComponent(url.pathname === '/' ? '/index.html' : url.pathname));
  if (!p.startsWith(web + path.sep)) { res.writeHead(403).end(); return; }
  fs.readFile(p, (e, b) => {
    if (e) { res.writeHead(404).end(); return; }
    res.setHeader('Content-Type', p.endsWith('.js') ? 'application/javascript'
      : p.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(b);
  });
});
let passed = 0;
const ok = (s) => { console.log('OK ' + s); passed++; };

const seedModel = {
  kind: 'model', model_id: '100', name: 'Ars Goetia - Bael', type: 'LORA', creator: 'Azriaelis',
  url: 'https://civitai.com/models/100', status: 'eligible', reason: 'ok',
  version_id: '1001', version_name: 'v1.0', base_model: 'Anima', size_kb: 102400,
  file_id: '10001', file_name: 'bael.safetensors', default_checked: true, local_path: '',
  versions: [{ version_id: '1001', version_name: 'v1.0', base_model: 'Anima', allowed: true, paid: false }],
  versions_count: 1,
};
const prefixItems = [
  { kind: 'prefix', model_id: '101', name: 'Ars Goetia - Paimon', type: 'LORA', base_model: 'Anima',
    version_id: '1011', version_name: 'v1.0', size_kb: 204800, file_id: '10101', status: 'eligible',
    reason: 'ok', default_checked: true, url: 'https://civitai.com/models/101',
    versions: [
      { version_id: '1011', version_name: 'v1.0', base_model: 'Anima', allowed: true, paid: false },
      { version_id: '1010', version_name: 'v0.9', base_model: 'Anima', allowed: true, paid: false },
    ], versions_count: 2 },
  { kind: 'prefix', model_id: '102', name: 'Ars Goetia - Agares', type: 'LORA', base_model: 'Pony',
    version_id: '1021', version_name: 'v1.0', size_kb: 51200, file_id: '10201', status: 'skipped_base',
    reason: 'base_not_allowed', default_checked: false, url: 'https://civitai.com/models/102',
    versions: [{ version_id: '1021', version_name: 'v1.0', base_model: 'Pony', allowed: false, paid: false }] },
  { kind: 'prefix', model_id: '103', name: 'Ars Goetia - Vassago', type: 'LORA', base_model: 'Anima',
    version_id: '1031', version_name: 'v1.0', size_kb: 10240, file_id: '10301', status: 'local',
    reason: 'local', default_checked: false, local_path: 'D:/models/vassago.safetensors',
    url: 'https://civitai.com/models/103' },
];
const recommended = [
  { kind: 'recommended', model_id: '140686', name: 'SDXL VAE', type: 'VAE', version_id: '155933',
    version_name: 'v1.0', file_id: '233666', file_name: 'sdxl_vae.safetensors', size_kb: 342671,
    is_vae: true, is_required: false, component_type: 'VAE', status: 'eligible', reason: 'vae',
    default_checked: true, url: 'https://civitai.com/models/140686' },
  { kind: 'recommended', model_id: '200001', name: 'Upscaler Pack', type: 'Upscaler', version_id: '200002',
    version_name: 'v2.0', file_id: '200003', file_name: '4x.pth', size_kb: 68812,
    is_vae: false, is_required: false, component_type: 'Upscaler', status: 'eligible', reason: 'optional',
    default_checked: false, url: 'https://civitai.com/models/200001' },
];
const catalogItems = [
  { model_id: '100', name: 'Ars Goetia - Bael', type: 'LORA', creator: 'Azriaelis', tags: ['ars goetia'],
    url: 'https://civitai.com/models/100', status: 'eligible', local: false, local_path: '', is_new: true,
    version: { version_id: '1001', name: 'v1.0', base_model: 'Anima', size_kb: 102400, file_id: '10001' },
    decision: { status: 'eligible', reason: 'ok' },
    sources: [{ source_kind: 'seed', source_name: 'Ars Goetia - Bael' }], last_seen: 1700000000 },
  { model_id: '102', name: 'Ars Goetia - Agares', type: 'LORA', creator: 'Azriaelis', tags: ['ars goetia'],
    url: 'https://civitai.com/models/102', status: 'skipped_policy', local: false, local_path: '',
    version: { version_id: '1021', name: 'v1.0', base_model: 'Pony', size_kb: 51200, file_id: '10201' },
    decision: { status: 'skipped_policy', reason: 'base_not_allowed' },
    sources: [{ source_kind: 'prefix', source_name: 'Ars Goetia' }], last_seen: 1700000100 },
  { model_id: '103', name: 'Ars Goetia - Vassago', type: 'LORA', creator: 'Azriaelis', tags: ['ars goetia'],
    url: 'https://civitai.com/models/103', status: 'local', local: true,
    local_path: 'D:/models/vassago.safetensors',
    version: { version_id: '1031', name: 'v1.0', base_model: 'Anima', size_kb: 10240, file_id: '10301' },
    decision: { status: 'local', reason: 'local' },
    sources: [{ source_kind: 'author', source_name: 'Azriaelis' }], last_seen: 1700000200 },
];

(async () => {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.addInitScript(init);
    await page.goto('http://127.0.0.1:' + server.address().port);
    await page.waitForFunction(() => window.__ready);
    await page.evaluate(({ seedModel, prefixItems, recommended, catalogItems }) => {
      const original = api.call.bind(api);
      window.__rm = {
        discoverStart: [], discoverState: 0, cancel: [], group: [], enqueue: [], follow: [],
        unfollow: [], decide: [], sync: 0, reeval: 0, alternatives: [], save: [], baseModels: 0,
        open: [], evaluate: [], cleanup: [], markSeen: 0, exportSettings: 0, importSettings: [],
        reset: 0, pendingList: 0, pendingDownload: [], pendingIgnore: [], pendingClear: 0,
      };
      window.__rmPending = [
        { model_id: '140686', title: 'SDXL VAE | Civitai', url: 'https://civitai.com/models/140686',
          tab_ids: [11], first_seen: 1700000000, status: 'pending',
          eval: { name: 'SDXL VAE', type: 'VAE', creator: 'someone', base_model: 'SDXL 1.0',
            version_id: '1406861', version_name: 'v1.0', size_kb: 342671, status: 'eligible',
            reason: 'ok', downloaded: false } },
        { model_id: '200001', title: 'Paid Pack | Civitai', url: 'https://civitai.com/models/200001',
          tab_ids: [12], first_seen: 1700000100, status: 'pending',
          eval: { name: 'Paid Pack', type: 'LORA', creator: 'x', base_model: 'Anima',
            version_id: '200002', version_name: 'v2.0', size_kb: 68812, status: 'skipped_paid',
            reason: 'paid', downloaded: false, paid_kind: 'early_access',
            paid_deadline: Math.floor(Date.now() / 1000) + 3 * 86400 } },
        { model_id: '300001', title: 'New Lora | Civitai', url: 'https://civitai.com/models/300001',
          tab_ids: [13], first_seen: 1700000200, status: 'pending',
          eval: { name: 'New Lora', type: 'LORA', creator: 'y', base_model: 'Anima',
            version_id: '300002', version_name: 'v1.0', size_kb: 102400, status: 'eligible',
            reason: 'ok', downloaded: false } },
      ];
      window.__rmFollows = [];
      window.__rmCatalog = catalogItems.map((x) => Object.assign({}, x));
      window.__rmCancelJob = null;
      window.__rmPageSize = 0;
      window.__rmMaxGb = 0.5;
      window.__rmFailFollow = false;
      const discoverResult = {
        ok: true, seed: { kind: 'model', id: '100', model_id: '100' },
        model: seedModel,
        collections: [{ id: '17525824', name: 'Ars Goetia', item_count: 53 }],
        recommended,
        author: { username: 'Azriaelis', total: 4, groups: [
          { kind: 'prefix', key: 'prefix:Ars Goetia', name: 'Ars Goetia', count: 3, confidence: 'medium' },
          { kind: 'author', key: 'all', name: '', count: 4, confidence: 'low' },
        ] },
        notes: [{ code: 'related.note.authorFailed', params: {}, text: 'x' }],
        policy: {}, plan_defaults: {}, follows: window.__rmFollows.slice(),
        options: { max_plan_gb: window.__rmMaxGb, catalog_auto_sync: false, workflow_download_enabled: true },
      };
      api.call = async (method, ...args) => {
        if (method === 'related_discover_start') {
          window.__rm.discoverStart.push(args);
          return { ok: true, job_id: 'job1', status: 'running' };
        }
        if (method === 'related_discover_state') {
          window.__rm.discoverState++;
          if (window.__rmCancelJob === args[0]) return { ok: true, status: 'cancelled', progress: {} };
          if (window.__rm.discoverState < 2) {
            return { ok: true, status: 'running', progress: { stage: 'author', current: 1, total: 3 } };
          }
          return { ok: true, status: 'done', progress: { stage: 'done' }, result: discoverResult };
        }
        if (method === 'related_discover_cancel') {
          window.__rm.cancel.push(args);
          window.__rmCancelJob = args[0];
          return { ok: true, status: 'running' };
        }
        if (method === 'related_group') {
          window.__rm.group.push(args);
          if (args[0] === 'prefix') return { ok: true, kind: 'prefix', confidence: 'medium', plan: { items: prefixItems } };
          return { ok: true, kind: args[0], confidence: 'low', plan: { items: prefixItems.slice(0, 1) } };
        }
        if (method === 'related_evaluate') {
          window.__rm.evaluate.push(args);
          const base = prefixItems.find((x) => x.model_id === args[0]) || seedModel;
          const ver = (base.versions || []).find((v) => v.version_id === args[1]) || {};
          return { ok: true, item: Object.assign({}, base, {
            version_id: args[1], version_name: ver.version_name || args[1], manual: true,
            status: 'eligible', reason: 'ok', default_checked: true,
          }) };
        }
        if (method === 'related_enqueue') {
          window.__rm.enqueue.push({ items: args[0], options: args[1] || {} });
          const options = args[1] || {};
          const totalKb = (args[0] || []).reduce((s, it) => s + Number(it.size_kb || 0), 0);
          if (Number(options.max_gb || 0) > 0 && !options.confirm && totalKb > Number(options.max_gb) * 1024 * 1024) {
            return { ok: false, needs_confirm: true, total_kb: totalKb, max_gb: options.max_gb,
              msg: 'too large', msg_code: 'related.msg.planTooLarge', msg_params: {} };
          }
          const items = (args[0] || []).map((it) => ({ model_id: it.model_id, version_id: it.version_id, ok: true }));
          return { ok: true, added: items.length, skipped: 0, failed: 0, items,
            started: options.start !== false, msg: 'ok' };
        }
        if (method === 'catalog_follow') {
          window.__rm.follow.push(args);
          window.__rmFollows.push({ kind: args[0], ref_id: args[1], name: args[2] });
          return { ok: true, follows: window.__rmFollows.slice() };
        }
        if (method === 'catalog_unfollow') {
          window.__rm.unfollow.push(args);
          window.__rmFollows = window.__rmFollows.filter((f) => !(f.kind === args[0] && f.ref_id === args[1]));
          return { ok: true, follows: window.__rmFollows.slice() };
        }
        if (method === 'catalog_search') {
          const query = String(args[0] || '').toLowerCase();
          const filters = args[1] || {};
          let rows = window.__rmCatalog.filter((item) => {
            if (query && ![item.name, item.creator, (item.tags || []).join(' ')].join(' ').toLowerCase().includes(query)) return false;
            if (filters.status && item.status !== filters.status) return false;
            if (filters.base_model && (item.version || {}).base_model !== filters.base_model) return false;
            return true;
          });
          const total = rows.length;
          const size = window.__rmPageSize || 50;
          const pages = Math.max(1, Math.ceil(total / size));
          const page = Math.min(Number(filters.page || 1), pages);
          rows = rows.slice((page - 1) * size, page * size);
          const follows = window.__rmFollows.map((f) => Object.assign({}, f,
            window.__rmFailFollow ? { last_error: 'boom', last_new_count: 0 } : { last_new_count: 1 }));
          return { ok: true, items: rows, total, page, pages, page_size: size,
            stats: { total: window.__rmCatalog.length, by_status: { eligible: 1, skipped_policy: 1, local: 1 },
              new_count: window.__rmCatalog.filter((x) => x.is_new).length,
              follows_failed: window.__rmFailFollow ? 1 : 0 },
            follows };
        }
        if (method === 'catalog_decide') {
          window.__rm.decide.push(args);
          return { ok: true, status: args[2] };
        }
        if (method === 'catalog_sync_follows') {
          window.__rm.sync++;
          return { ok: true, synced: 1, failed: 0, total_new: 2, new_items: [], results: [] };
        }
        if (method === 'catalog_reevaluate') {
          window.__rm.reeval++;
          return { ok: true, total: 3, changed: 1 };
        }
        if (method === 'catalog_cleanup') {
          window.__rm.cleanup.push(args);
          const ids = args[3];
          if (Array.isArray(ids)) {
            window.__rmCatalog = window.__rmCatalog.filter((x) => !ids.includes(x.model_id));
          }
          return { ok: true, deleted_models: Array.isArray(ids) ? ids.length : 0, deleted_decisions: 0,
            pruned: 0, msg: 'ok', msg_code: 'catalog.msg.cleanupDone',
            msg_params: { models: 1, decisions: 0, pruned: 0 } };
        }
        if (method === 'catalog_mark_seen') {
          window.__rm.markSeen++;
          window.__rmCatalog.forEach((x) => { x.is_new = false; });
          return { ok: true, cleared: 1 };
        }
        if (method === 'catalog_alternatives') {
          window.__rm.alternatives.push(args);
          return { ok: true, items: [
            { kind: 'model', model_id: '101', name: 'Alt by author', type: 'LORA', base_model: 'Anima',
              version_id: '1011', version_name: 'v1.0', size_kb: 204800, file_id: '10101',
              status: 'eligible', reason: 'ok', default_checked: true, source: 'author',
              url: 'https://civitai.com/models/101' },
          ] };
        }
        if (method === 'related_settings') {
          return { ok: true, policy: { mode: 'allow', list: ['Anima', 'Krea 2'], overrides: [],
              version_pick: 'newest_allowed_base', max_age_months: 0, min_downloads: 0,
              exclude_early_access: true },
            plan_defaults: { include_required: true, include_vae: true, include_optional: false },
            options: { max_plan_gb: window.__rmMaxGb, catalog_auto_sync: false, workflow_download_enabled: true,
              tab_new_auto_download: false, tab_new_auto_download_require_base: true,
              tab_new_auto_download_followed_only: false, tab_new_auto_download_min_dwell_s: 0,
              tab_new_auto_close_downloaded: false },
            base_models: ['Anima', 'Krea 2', 'Pony'] };
        }
        if (method === 'tab_pending_list') {
          window.__rm.pendingList++;
          return { ok: true, items: window.__rmPending.slice(),
            counts: { pending: window.__rmPending.length }, evaluated: 0, unevaluated: 0 };
        }
        if (method === 'tab_pending_download') {
          window.__rm.pendingDownload.push(args[0]);
          const picked = args[0] || [];
          window.__rmPending = window.__rmPending.filter((x) => !picked.includes(x.model_id));
          return { ok: true, added: picked.length, skipped: 0, failed: 0,
            items: picked.map((id) => ({ model_id: id, ok: true })), msg: 'ok' };
        }
        if (method === 'tab_pending_ignore') {
          window.__rm.pendingIgnore.push(args[0]);
          const picked = args[0] || [];
          window.__rmPending = window.__rmPending.filter((x) => !picked.includes(x.model_id));
          return { ok: true, changed: picked.length, msg: 'ok' };
        }
        if (method === 'tab_pending_clear') {
          window.__rm.pendingClear++;
          const n = window.__rmPending.length;
          window.__rmPending = [];
          return { ok: true, changed: n, msg: 'ok' };
        }
        if (method === 'related_base_models') {
          window.__rm.baseModels++;
          return { ok: true, base_models: ['Anima', 'Krea 2', 'Pony'] };
        }
        if (method === 'related_save_settings') {
          window.__rm.save.push(args);
          return { ok: true, policy: args[0], plan_defaults: args[1], options: args[2], msg: 'ok' };
        }
        if (method === 'related_export_settings') {
          window.__rm.exportSettings++;
          return { ok: true, version: 1,
            policy: { mode: 'allow', list: ['Anima'], overrides: [{ model_id: '100', mode: 'allow', list: ['Pony'] }] },
            plan_defaults: { include_required: true, include_vae: true, include_optional: false },
            options: { max_plan_gb: 3, catalog_auto_sync: true, workflow_download_enabled: true } };
        }
        if (method === 'related_import_settings') {
          window.__rm.importSettings.push(args);
          return { ok: true, policy: { mode: 'allow', list: ['Anima', 'Krea 2'], overrides: [] },
            plan_defaults: { include_required: true, include_vae: true, include_optional: false },
            options: { max_plan_gb: 3, catalog_auto_sync: true, workflow_download_enabled: true }, msg: 'ok' };
        }
        if (method === 'related_reset_settings') {
          window.__rm.reset++;
          return { ok: true, policy: { mode: 'allow', list: ['Anima', 'Krea 2'], overrides: [] },
            plan_defaults: { include_required: true, include_vae: true, include_optional: false },
            options: { max_plan_gb: 0, catalog_auto_sync: false, workflow_download_enabled: true }, msg: 'ok' };
        }
        if (method === 'open_url') { window.__rm.open.push(args[0]); return true; }
        return original(method, ...args);
      };
    }, { seedModel, prefixItems, recommended, catalogItems });

    await page.evaluate(() => switchPage('download'));
    await page.locator('#btnRelatedDiscover').click();
    await page.locator('#relatedPanel').waitFor({ state: 'visible' });
    ok('下载页「关联发现」按钮打开面板');

    await page.locator('#rmSeedUrl').fill('https://civitai.com/models/100');
    await page.locator('#rmDiscover').click();
    await page.waitForFunction(() => window.__rm.discoverStart.length === 1);
    await page.waitForFunction(() => document.querySelector('.rm-seed-card'));
    const polls = await page.evaluate(() => window.__rm.discoverState);
    assert(polls >= 2, 'progress polled');
    let text = await page.locator('#relatedPanel').innerText();
    assert(text.includes('Ars Goetia - Bael'));
    assert(text.includes('Ars Goetia'));
    assert(text.includes('SDXL VAE'));
    ok('异步发现：轮询进度并渲染种子模型、合集与推荐资源');

    const vaeChecked = await page.locator('[data-rm-check="140686:155933:233666"]').isChecked();
    const optionalChecked = await page.locator('[data-rm-check="200001:200002:200003"]').isChecked();
    assert.equal(vaeChecked, true, 'VAE 默认勾选');
    assert.equal(optionalChecked, false, '可选资源默认不勾选');
    ok('推荐资源里 VAE 默认勾选、可选资源默认不勾选');

    let footer = await page.locator('.rm-footer-info').innerText();
    assert(footer.includes('2'), footer);
    ok('底部显示已选数量与合计大小');

    await page.locator('[data-rm-toggle="author:prefix:Ars Goetia"]').click();
    await page.waitForFunction(() => window.__rm.group.length === 1);
    await page.waitForFunction(() => document.querySelectorAll('[data-rm-group="author:prefix:Ars Goetia"] .rm-item').length === 3);
    const allowedChecked = await page.locator('[data-rm-check="101:1011:10101"]').isChecked();
    const blockedDisabled = await page.locator('[data-rm-check="102:1021:10201"]').isDisabled();
    const localDisabled = await page.locator('[data-rm-check="103:1031:10301"]').isDisabled();
    assert.equal(allowedChecked, true, '白名单内条目默认勾选');
    assert.equal(blockedDisabled, true, '白名单外条目不可勾选');
    assert.equal(localDisabled, true, '本地已有条目不可勾选');
    ok('懒加载分组：白名单内默认勾选，白名单外/本地已有禁用');

    const versionSelect = page.locator('[data-rm-version="101:1011:10101"]');
    assert.equal(await versionSelect.count(), 1, '多版本条目显示版本下拉');
    await versionSelect.selectOption('1010');
    await page.waitForFunction(() => window.__rm.evaluate.length === 1);
    const evalArgs = await page.evaluate(() => window.__rm.evaluate[0]);
    assert.deepEqual(evalArgs, ['101', '1010', 'prefix']);
    await page.waitForFunction(() => document.querySelector('[data-rm-check="101:1010:10101"]'));
    assert.equal(await page.locator('[data-rm-check="101:1010:10101"]').isChecked(), true, '切换版本后保持勾选');
    ok('计划逐项版本切换：调用 related_evaluate 并更新条目');

    await page.locator('[data-rm-selnone="author:prefix:Ars Goetia"]').click();
    await page.locator('[data-rm-selall="author:prefix:Ars Goetia"]').click();
    footer = await page.locator('.rm-footer-info').innerText();
    assert(footer.includes('3'), footer);
    ok('分组全选/全不选只影响可勾选条目');

    await page.locator('[data-rm-follow][data-rm-follow-ref="17525824"]').click();
    await page.waitForFunction(() => window.__rm.follow.length === 1);
    const followArgs = await page.evaluate(() => window.__rm.follow[0]);
    assert.deepEqual(followArgs, ['collection', '17525824', 'Ars Goetia']);
    ok('关注合集调用 catalog_follow');

    await page.locator('#rmStartNow').uncheck();
    await page.locator('#rmEnqueue').click();
    await page.waitForFunction(() => window.__rm.enqueue.length === 1);
    await page.waitForFunction(() => !document.querySelector('#rmConfirmMask').hidden);
    const firstEnqueue = await page.evaluate(() => window.__rm.enqueue[0]);
    assert.equal(firstEnqueue.options.max_gb, 0.5);
    assert.equal(firstEnqueue.options.confirm, false);
    assert.equal(firstEnqueue.options.start, false);
    const ids = firstEnqueue.items.map((p) => p.model_id).sort();
    assert.deepEqual(ids, ['100', '101', '140686']);
    const vae = firstEnqueue.items.find((p) => p.model_id === '140686');
    assert.equal(vae.file_id, '233666');
    assert.equal(vae.source_kind, 'recommended');
    const prefix = firstEnqueue.items.find((p) => p.model_id === '101');
    assert.equal(prefix.version_id, '1010');
    assert.equal(prefix.source_kind, 'prefix');
    assert.equal(prefix.source_ref, 'Azriaelis|Ars Goetia');
    ok('超过体积上限先弹确认框，且提交勾选条目（含版本/文件/来源/选项）');

    await page.locator('#rmConfirmOk').click();
    await page.waitForFunction(() => window.__rm.enqueue.length === 2);
    const secondEnqueue = await page.evaluate(() => window.__rm.enqueue[1]);
    assert.equal(secondEnqueue.options.confirm, true);
    assert.equal(secondEnqueue.options.start, false);
    await page.waitForFunction(() => document.querySelector('#rmStatus').textContent.includes('3'));
    const statusText = await page.locator('#rmStatus').innerText();
    assert(statusText.includes('未开始') || statusText.includes('暂停'), statusText);
    ok('确认后入队；仅入队不开始（start=false）并提示任务保持暂停');

    await page.evaluate(() => switchPage('catalog'));
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 3);
    text = await page.locator('#page-catalog').innerText();
    assert(text.includes('Ars Goetia - Bael') && text.includes('Ars Goetia - Agares'));
    assert(text.includes('新'), 'new badge');
    ok('模型目录页加载并渲染目录条目、新条目标记与关注列表');

    await page.waitForFunction(() => document.querySelectorAll('#tabPendingList .rm-pending-row').length === 3);
    let pendingText = await page.locator('#tabPendingCard').innerText();
    assert(pendingText.includes('SDXL VAE') && pendingText.includes('Paid Pack'));
    assert(pendingText.includes('限时解锁') || pendingText.includes('Unlocks free'), pendingText);
    assert.equal(await page.locator('[data-tab-pending-check="200001"]').isDisabled(), true, '付费条目不可勾选');
    assert.equal(await page.locator('[data-tab-pending-check="140686"]').isDisabled(), false);
    await page.locator('[data-tab-pending-toggle="140686"]').click();
    assert.equal(await page.locator('[data-tab-pending-check="140686"]').isChecked(), true);
    assert.equal(await page.locator('#tabPendingDownload').isDisabled(), false);
    await page.locator('#tabPendingDownload').click();
    await page.waitForFunction(() => window.__rm.pendingDownload.length === 1);
    const pendingDlArgs = await page.evaluate(() => window.__rm.pendingDownload[0]);
    assert.deepEqual(pendingDlArgs, ['140686']);
    await page.waitForFunction(() => document.querySelectorAll('#tabPendingList .rm-pending-row').length === 2);
    ok('新标签页待确认：展示候选、付费禁用、勾选后下载选中');

    await page.locator('[data-tab-pending-toggle="300001"]').click();
    await page.locator('#tabPendingIgnore').click();
    await page.waitForFunction(() => window.__rm.pendingIgnore.length === 1);
    const pendingIgArgs = await page.evaluate(() => window.__rm.pendingIgnore[0]);
    assert.deepEqual(pendingIgArgs, ['300001']);
    await page.waitForFunction(() => document.querySelectorAll('#tabPendingList .rm-pending-row').length === 1);
    await page.locator('#tabPendingClear').click();
    await page.waitForFunction(() => window.__rm.pendingClear === 1);
    await page.waitForFunction(() => document.querySelector('#tabPendingList .rm-empty'));
    ok('新标签页待确认：忽略选中与全部忽略');

    await page.locator('#catSearch').fill('vassago');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 1);
    await page.locator('#catSearch').fill('');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 3);
    await page.locator('#catStatus').selectOption('skipped_policy');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 1);
    await page.locator('#catStatus').selectOption('');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 3);
    ok('目录搜索与状态筛选走服务端查询');

    await page.evaluate(() => { window.__rmPageSize = 2; });
    await page.locator('#catSearch').fill('a');
    await page.waitForFunction(() => (document.querySelector('#catPager .rm-pager-info') || {}).textContent?.includes('/ 2'));
    let pager = await page.locator('#catPager').innerText();
    assert(pager.includes('2'), pager);
    await page.locator('#catPager [data-cat-page="2"]').click();
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 1);
    await page.evaluate(() => { window.__rmPageSize = 0; });
    await page.locator('#catSearch').fill('');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 3);
    ok('目录分页：上一页/下一页与页码信息');

    await page.locator('[data-cat-decide="wanted_later"][data-cat-model="100"]').click();
    await page.waitForFunction(() => window.__rm.decide.length === 1);
    const decideArgs = await page.evaluate(() => window.__rm.decide[0]);
    assert.deepEqual(decideArgs, ['100', '1001', 'wanted_later', '']);
    ok('稍后找回调用 catalog_decide');

    await page.locator('[data-cat-alt="100"]').click();
    await page.waitForFunction(() => window.__rm.alternatives.length === 1);
    await page.waitForFunction(() => document.querySelector('#rmAltMask .rm-item'));
    text = await page.locator('#rmAltMask').innerText();
    assert(text.includes('Alt by author'));
    await page.locator('[data-rm-alt-enqueue]').click();
    await page.waitForFunction(() => window.__rm.enqueue.length === 3);
    await page.locator('[data-rm-alt-close]').click();
    ok('找替代弹窗展示替代模型并可加入队列');

    await page.locator('#catSync').click();
    await page.waitForFunction(() => window.__rm.sync === 1);
    await page.locator('#catReeval').click();
    await page.waitForFunction(() => window.__rm.reeval === 1);
    ok('同步关注与重新评估按钮调用对应 RPC');

    await page.evaluate(() => { window.__rmFailFollow = true; });
    await page.locator('#catReeval').click();
    await page.waitForFunction(() => window.__rm.reeval === 2);
    await page.waitForFunction(() => document.querySelector('.rm-follow-chip.error'));
    text = await page.locator('#catFollows').innerText();
    assert(text.includes('失败') || text.includes('Failed'), text);
    await page.evaluate(() => { window.__rmFailFollow = false; });
    ok('关注同步失败在关注列表可见');

    await page.locator('#catMarkSeen').click();
    await page.waitForFunction(() => window.__rm.markSeen === 1);
    await page.waitForFunction(() => !document.querySelector('.rm-cat-row .rm-badge.new'));
    ok('标为已读调用 catalog_mark_seen 并清除新标记');

    await page.locator('[data-cat-delete="102"]').click();
    await page.waitForFunction(() => window.__rm.cleanup.length === 1);
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 2);
    const cleanupArgs = await page.evaluate(() => window.__rm.cleanup[0]);
    assert.deepEqual(cleanupArgs, [0, true, false, ['102']]);
    await page.locator('#catCleanup').click();
    await page.waitForFunction(() => window.__rm.cleanup.length === 2);
    const cleanupAll = await page.evaluate(() => window.__rm.cleanup[1]);
    assert.equal(cleanupAll[0], 180);
    ok('目录删除单条与清理过期条目调用 catalog_cleanup');

    await page.locator('#catSettings').click();
    await page.waitForFunction(() => !document.querySelector('#rmSettingsMask').hidden);
    await page.waitForFunction(() => document.querySelector('#rmPolicyList'));
    let listValue = await page.locator('#rmPolicyList').inputValue();
    assert(listValue.includes('Anima') && listValue.includes('Krea 2'));
    await page.locator('#rmLoadBaseModels').click();
    await page.waitForFunction(() => window.__rm.baseModels === 1);
    await page.waitForFunction(() => document.querySelectorAll('#rmBaseChips .rm-chip').length === 3);
    await page.locator('[data-rm-chip="Pony"]').click();
    listValue = await page.locator('#rmPolicyList').inputValue();
    assert(listValue.includes('Pony'));
    await page.locator('#rmPolicyOverrides').fill('[{"model_id":"100","mode":"allow","list":["Pony"]}]');
    await page.locator('#rmMaxPlanGb').fill('3');
    await page.locator('#rmCatalogAutoSync').check();
    await page.locator('#rmIncludeVae').uncheck();
    assert.equal(await page.locator('#rmTabNewAuto').isChecked(), false, '新标签页自动下载默认关闭');
    await page.locator('#rmTabNewAuto').check();
    await page.locator('#rmTabNewMinDwell').fill('30');
    await page.locator('#rmTabNewAutoClose').check();
    await page.locator('#rmExportSettings').click();
    await page.waitForFunction(() => window.__rm.exportSettings === 1);
    const exported = await page.locator('#rmPolicyIO').inputValue();
    assert(exported.includes('"policy"'));
    await page.locator('#rmSettingsSave').click();
    await page.waitForFunction(() => window.__rm.save.length === 1);
    const saveArgs = await page.evaluate(() => window.__rm.save[0]);
    assert.equal(saveArgs[0].mode, 'allow');
    assert(saveArgs[0].list.includes('Pony'));
    assert.equal(saveArgs[0].overrides[0].model_id, '100');
    assert.equal(saveArgs[1].include_vae, false);
    assert.equal(saveArgs[1].include_required, true);
    assert.equal(saveArgs[2].max_plan_gb, 3);
    assert.equal(saveArgs[2].catalog_auto_sync, true);
    assert.equal(saveArgs[2].tab_new_auto_download, true);
    assert.equal(saveArgs[2].tab_new_auto_download_min_dwell_s, 30);
    assert.equal(saveArgs[2].tab_new_auto_close_downloaded, true);
    assert.equal(saveArgs[2].tab_new_auto_download_require_base, true);
    await page.waitForFunction(() => document.querySelector('#rmSettingsMask').hidden);
    await page.locator('#catSettings').click();
    await page.waitForFunction(() => !document.querySelector('#rmSettingsMask').hidden);
    await page.waitForFunction(() => document.querySelector('#rmPolicyIO'));
    await page.locator('#rmPolicyIO').fill(exported);
    await page.locator('#rmImportSettings').click();
    await page.waitForFunction(() => window.__rm.importSettings.length === 1);
    await page.locator('#rmSettingsReset').click();
    await page.waitForFunction(() => window.__rm.reset === 1);
    await page.locator('[data-rm-settings-close]').first().click();
    await page.waitForFunction(() => document.querySelector('#rmSettingsMask').hidden);
    ok('策略设置：底模列表、覆盖规则、选项、导出/导入/恢复默认并保存');

    await page.evaluate(() => switchPage('download'));
    if (!(await page.locator('#relatedPanel').isVisible())) await page.locator('#btnRelatedDiscover').click();
    await page.locator('#relatedPanel').waitFor({ state: 'visible' });
    await page.evaluate(() => { window.__rmCancelJob = null; window.__rm.discoverState = 0; });
    await page.locator('#rmSeedUrl').fill('https://civitai.com/models/100');
    const beforeStart = await page.evaluate(() => window.__rm.discoverStart.length);
    await page.locator('#rmDiscover').click();
    await page.waitForFunction((n) => window.__rm.discoverStart.length === n, beforeStart + 1);
    await page.waitForFunction(() => !document.querySelector('#rmCancel').hidden);
    await page.locator('#rmCancel').click();
    await page.waitForFunction(() => window.__rm.cancel.length === 1);
    await page.waitForFunction(() => document.querySelector('#rmStatus').textContent.includes('取消'));
    ok('发现过程可取消并显示已取消状态');

    assert.deepEqual(errors, []);
    ok('无页面脚本错误');
    console.log('PASS ' + passed + ' checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
