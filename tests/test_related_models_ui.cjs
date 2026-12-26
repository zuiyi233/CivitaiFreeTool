/* 关联发现面板 + 模型目录页：发现、默认勾选、入队、关注、决策、替代、策略设置。 */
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
};
const prefixItems = [
  { kind: 'prefix', model_id: '101', name: 'Ars Goetia - Paimon', type: 'LORA', base_model: 'Anima',
    version_id: '1011', version_name: 'v1.0', size_kb: 204800, file_id: '10101', status: 'eligible',
    reason: 'ok', default_checked: true, url: 'https://civitai.com/models/101' },
  { kind: 'prefix', model_id: '102', name: 'Ars Goetia - Agares', type: 'LORA', base_model: 'Pony',
    version_id: '1021', version_name: 'v1.0', size_kb: 51200, file_id: '10201', status: 'skipped_base',
    reason: 'base_not_allowed', default_checked: false, url: 'https://civitai.com/models/102' },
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
    url: 'https://civitai.com/models/100', status: 'eligible', local: false, local_path: '',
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
        discover: [], group: [], enqueue: [], follow: [], unfollow: [], decide: [],
        sync: 0, reeval: 0, alternatives: [], save: [], baseModels: 0, open: [],
      };
      window.__rmFollows = [];
      window.__rmCatalog = catalogItems;
      api.call = async (method, ...args) => {
        if (method === 'related_discover') {
          window.__rm.discover.push(args);
          return {
            ok: true, seed: { kind: 'model', id: '100', model_id: '100' },
            model: seedModel,
            collections: [{ id: '17525824', name: 'Ars Goetia', item_count: 53 }],
            recommended,
            author: { username: 'Azriaelis', total: 4, groups: [
              { kind: 'prefix', key: 'prefix:Ars Goetia', name: 'Ars Goetia', count: 3, confidence: 'medium' },
              { kind: 'author', key: 'all', name: '', count: 4, confidence: 'low' },
            ] },
            notes: [], policy: {}, plan_defaults: {},
          };
        }
        if (method === 'related_group') {
          window.__rm.group.push(args);
          if (args[0] === 'prefix') return { ok: true, kind: 'prefix', confidence: 'medium', plan: { items: prefixItems } };
          return { ok: true, kind: args[0], confidence: 'low', plan: { items: prefixItems.slice(0, 1) } };
        }
        if (method === 'related_enqueue') {
          window.__rm.enqueue.push(args[0]);
          const items = (args[0] || []).map((it) => ({ model_id: it.model_id, version_id: it.version_id, ok: true }));
          return { ok: true, added: items.length, skipped: 0, failed: 0, items, msg: 'ok' };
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
          return { ok: true, items: window.__rmCatalog, stats: { total: 3, by_status: { eligible: 1, skipped_policy: 1, local: 1 } }, follows: window.__rmFollows.slice() };
        }
        if (method === 'catalog_decide') {
          window.__rm.decide.push(args);
          return { ok: true, status: args[2] };
        }
        if (method === 'catalog_sync_follows') {
          window.__rm.sync++;
          return { ok: true, synced: 1, total_new: 2, new_items: [] };
        }
        if (method === 'catalog_reevaluate') {
          window.__rm.reeval++;
          return { ok: true, total: 3, changed: 1 };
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
          return { ok: true, policy: { mode: 'allow', list: ['Anima', 'Krea 2'], version_pick: 'newest_allowed_base', max_age_months: 0, min_downloads: 0, exclude_early_access: true },
            plan_defaults: { include_required: true, include_vae: true, include_optional: false }, base_models: ['Anima', 'Krea 2', 'Pony'] };
        }
        if (method === 'related_base_models') {
          window.__rm.baseModels++;
          return { ok: true, base_models: ['Anima', 'Krea 2', 'Pony'] };
        }
        if (method === 'related_save_settings') {
          window.__rm.save.push(args);
          return { ok: true, policy: args[0], plan_defaults: args[1], msg: 'ok' };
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
    await page.waitForFunction(() => window.__rm.discover.length === 1);
    await page.waitForFunction(() => document.querySelector('.rm-seed-card'));
    let text = await page.locator('#relatedPanel').innerText();
    assert(text.includes('Ars Goetia - Bael'));
    assert(text.includes('Ars Goetia'));
    assert(text.includes('SDXL VAE'));
    ok('发现结果渲染种子模型、合集与推荐资源');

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

    await page.locator('#rmEnqueue').click();
    await page.waitForFunction(() => window.__rm.enqueue.length === 1);
    const payload = await page.evaluate(() => window.__rm.enqueue[0]);
    const ids = payload.map((p) => p.model_id).sort();
    assert.deepEqual(ids, ['100', '101', '140686']);
    const vae = payload.find((p) => p.model_id === '140686');
    assert.equal(vae.file_id, '233666');
    assert.equal(vae.source_kind, 'recommended');
    const prefix = payload.find((p) => p.model_id === '101');
    assert.equal(prefix.source_kind, 'prefix');
    assert.equal(prefix.source_ref, 'Azriaelis|Ars Goetia');
    await page.waitForFunction(() => document.querySelector('#rmStatus').textContent.includes('3'));
    ok('加入下载队列提交勾选条目（含版本/文件/来源）');

    await page.evaluate(() => switchPage('catalog'));
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 3);
    text = await page.locator('#page-catalog').innerText();
    assert(text.includes('Ars Goetia - Bael') && text.includes('Ars Goetia - Agares'));
    assert(text.includes('已关注') || text.includes('Ars Goetia'));
    ok('模型目录页加载并渲染目录条目与关注列表');

    await page.locator('#catSearch').fill('vassago');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 1);
    await page.locator('#catSearch').fill('');
    await page.locator('#catStatus').selectOption('skipped_policy');
    await page.waitForFunction(() => document.querySelectorAll('.rm-cat-row').length === 1);
    await page.locator('#catStatus').selectOption('');
    ok('目录搜索与状态筛选生效');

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
    await page.waitForFunction(() => window.__rm.enqueue.length === 2);
    await page.locator('[data-rm-alt-close]').click();
    ok('找替代弹窗展示替代模型并可加入队列');

    await page.locator('#catSync').click();
    await page.waitForFunction(() => window.__rm.sync === 1);
    await page.locator('#catReeval').click();
    await page.waitForFunction(() => window.__rm.reeval === 1);
    ok('同步关注与重新评估按钮调用对应 RPC');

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
    await page.locator('#rmIncludeVae').uncheck();
    await page.locator('#rmSettingsSave').click();
    await page.waitForFunction(() => window.__rm.save.length === 1);
    const saveArgs = await page.evaluate(() => window.__rm.save[0]);
    assert.equal(saveArgs[0].mode, 'allow');
    assert(saveArgs[0].list.includes('Pony'));
    assert.equal(saveArgs[1].include_vae, false);
    assert.equal(saveArgs[1].include_required, true);
    await page.waitForFunction(() => document.querySelector('#rmSettingsMask').hidden);
    ok('策略设置弹窗加载底模列表、切换 chip 并保存');

    assert.deepEqual(errors, []);
    ok('无页面脚本错误');
    console.log('PASS ' + passed + ' checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });
