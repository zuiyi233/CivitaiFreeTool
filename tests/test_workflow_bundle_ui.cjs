/* 工作流迁移包：假桥真实 Chromium，验证导出、预览、确认前零动作与交接。 */
const fs = require('node:fs'), http = require('node:http'), path = require('node:path'), assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const root = path.resolve(__dirname, '..'), web = path.join(root, 'web');
const source = fs.readFileSync(path.join(__dirname, 'test_ui_preferences.cjs'), 'utf8').replace(/\r\n/g, '\n');
const begin = source.indexOf('await page.addInitScript(') + 'await page.addInitScript('.length;
const end = source.indexOf('\n    });\n    const url', begin) + 6;
const init = eval('(' + source.slice(begin, end) + ')');
const server = http.createServer((req, res) => {
  const pathname = new URL(req.url, 'http://localhost').pathname;
  const p = path.resolve(web, '.' + decodeURIComponent(pathname === '/' ? '/index.html' : pathname));
  if (!p.startsWith(web + path.sep)) { res.writeHead(403).end(); return; }
  fs.readFile(p, (e, b) => {
    if (e) { res.writeHead(404).end(); return; }
    res.setHeader('Content-Type', p.endsWith('.js') ? 'application/javascript' : p.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(b);
  });
});
let passed = 0;
const ok = (s) => { console.log('OK ' + s); passed++; };
const bundle = {
  schema_version: 1, kind: 'cft-workflow-bundle', title: '景观迁移包',
  source: { file: 'landscape.json', url: '' },
  workflow: { file: 'landscape.json', node_count: 2 },
  workflow_file: { name: 'landscape.json', text: '{"nodes": []}' },
  recipe: {
    schema_version: 1, kind: 'workflow', title: '景观迁移包', source: { file: 'landscape.json' },
    models: [
      { name: 'exact.safetensors', model_id: '1', version_id: '42', file_ids: ['7'] },
      { name: 'candidate.safetensors' },
      { name: 'local.safetensors' },
    ],
    nodes: [{ class_type: 'B1' }], notes: [],
  },
  node_plan: { missing: [{ title: 'Pack B', classes: ['B1'] }], packs: [] },
  notes: [],
};
const models = [
  { name: 'exact.safetensors', ref: 'exact.safetensors', local: false, match: 'exact',
    model_id: '1', version_id: '42', file_ids: ['7'], can_download: true,
    download: { model_id: '1', version_id: '42', file_ids: ['7'], name: 'exact.safetensors' } },
  { name: 'candidate.safetensors', ref: 'candidate.safetensors', local: false, match: 'candidate' },
  { name: 'local.safetensors', ref: 'local.safetensors', local: true, match: 'local' },
];
const plan = {
  ready: false,
  models: { total: 3, local: 1, exact: 1, candidate: 1, ambiguous: 0, items: models },
  nodes: { mode: 'manager-map', required: 1,
    missing: [{ class_type: 'B1', count: 1, packs: [{ title: 'Pack B' }] }],
    unknown: [], unknown_total: 0, ignored: [] },
  environment: {
    summary: { installed: 0, disabled: 0, missing_packs: 1, conflicts: 0, load_errors: 0 },
    missing_packs: [{ title: 'Pack B', repo: 'https://github.com/a/b', classes: ['B1'],
      install_hint: 'git clone https://github.com/a/b <ComfyUI>/custom_nodes/b' }],
    conflicts: [], load_errors: [],
  },
  paths: { comfy_root: 'D:/ComfyUI', models_root: 'D:/ComfyUI/models', exists: true,
    writable: true, type_dirs: ['loras'], type_dirs_missing: ['vae'] },
  comfyui: { root: 'D:/ComfyUI', url: 'http://127.0.0.1:8188', reachable: false, mode: 'manager-map' },
  workflow: { file: 'landscape.json', node_count: 2, has_file: true, encoding: 'text', bytes: 12 },
  blockers: [
    { code: 'exact_models', count: 1, action: 'download_exact', label: '有 1 个模型可按版本精确补齐' },
    { code: 'missing_models', count: 1, action: 'open_dependency_panel', label: '有 1 个模型需要选择版本或候选' },
    { code: 'missing_nodes', count: 1, action: 'open_node_environment', label: '有 1 类节点缺失' },
    { code: 'comfyui_offline', count: 1, action: 'refresh_runtime', label: 'ComfyUI 未连接，无法确认节点是否齐全' },
  ],
  actions: [], warnings: ['离线无法确认节点'],
};
const exportFixture = {
  ok: true, bundle, json: JSON.stringify(bundle, null, 2),
  filename: 'cft-workflow-landscape.cftbundle',
  warnings: ['工作流 JSON 无法解析；仍可保存，但不保证 ComfyUI 能打开'],
};
const inspectFixture = {
  ok: true, bundle, plan,
  warnings: ['离线无法确认节点'],
};
const restoreModels = {
  ok: true, need_confirm: false, plan,
  downloads: { ok: true, task_ids: ['t1', 't2'], items: [], msg: '' },
  workflow_file: { ok: true, saved: false, skipped: true, msg: '未指定目标目录' },
  errors: [], warnings: [],
};
const restoreSave = {
  ok: true, need_confirm: false, plan,
  downloads: { ok: true, skipped: true, msg: '未选择下载模型', items: [], task_ids: [] },
  workflow_file: { ok: true, saved: true, path: 'D:/out/landscape.json', msg: '工作流文件已保存' },
  errors: [], warnings: [],
};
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
    await page.evaluate(() => {
      const original = api.call.bind(api);
      window.__calls = [];
      window.__restores = [];
      api.call = async (method, ...args) => {
        window.__calls.push({ method, args });
        if (method === 'workflow_model_matches') return JSON.stringify([]);
        if (method === 'export_workflow_bundle') return JSON.stringify(window.__exportFixture);
        if (method === 'save_recipe_file') return { ok: true, msg: '迁移包已保存' };
        if (method === 'inspect_workflow_bundle') return JSON.stringify(window.__inspectFixture);
        if (method === 'restore_workflow_bundle') {
          window.__restores.push(args);
          return JSON.stringify(args[4] ? window.__restoreSave : window.__restoreModels);
        }
        if (method === 'pick_dir') return 'D:/out';
        if (method === 'resolve_model_dependencies') {
          return JSON.stringify({ ok: true, items: (args[0] || []).map((r) => ({
            ref: r.name || r.ref, name: r.name || r.ref, local: false,
            match: 'candidate', search_query: r.name || r.ref,
          })) });
        }
        if (method === 'download_model_dependencies') { window.__downloaded = true; return JSON.stringify({ ok: true, items: [] }); }
        return original(method, ...args);
      };
      window.__exportFixture = null;
      window.__inspectFixture = null;
      window.__restoreModels = null;
      window.__restoreSave = null;
      window.__downloaded = false;
    });
    await page.evaluate((data) => {
      window.__exportFixture = data.exportFixture;
      window.__inspectFixture = data.inspectFixture;
      window.__restoreModels = data.restoreModels;
      window.__restoreSave = data.restoreSave;
      switchPage('workflow');
      return wfRenderResult({ ok: true, file: 'landscape.json', source_path: 'D:/out/landscape.json',
        node_count: 2, nodes: [{ type: 'B1' }], models: ['exact.safetensors'] });
    }, { exportFixture, inspectFixture, restoreModels, restoreSave });
    await page.locator('#wfBundle').click();
    await page.locator('.bundle-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.bundle-dialog').innerText.includes('景观迁移包'));
    let text = await page.locator('.bundle-dialog').innerText();
    assert(text.includes('含工作流') && text.includes('cft-workflow-landscape.cftbundle'));
    assert(text.includes('cft-workflow-bundle') && text.includes('无法解析'));
    ok('工作流页可导出迁移包，显示本体/配方/节点计划与提示');
    await page.locator('[data-act="save"]').click();
    await page.waitForFunction(() => window.__calls.some((c) => c.method === 'save_recipe_file' && c.args[2] === 'bundle'));
    const saved = await page.evaluate(() => window.__calls.filter((c) => c.method === 'save_recipe_file').at(-1));
    assert.equal(saved.args[1], 'cft-workflow-landscape.cftbundle');
    assert((await page.locator('.bundle-dialog').innerText()).includes('迁移包已保存'));
    ok('迁移包保存走系统另存为，扩展名为 .cftbundle');
    await page.evaluate(() => CftBundle.close());
    await page.locator('.bundle-dialog').waitFor({ state: 'detached' });

    await page.evaluate(() => { switchPage('library'); document.querySelector('#libBundleBtn').click(); });
    await page.locator('.bundle-dialog').waitFor();
    await page.locator('.insp-import-text').fill('{"schema_version":1,"kind":"cft-workflow-bundle","workflow_file":{"name":"landscape.json","text":"{}"}}');
    await page.locator('[data-act="parse"]').click();
    await page.waitForFunction(() => document.querySelector('.bundle-dialog').innerText.includes('景观迁移包'));
    text = await page.locator('.bundle-dialog').innerText();
    assert(text.includes('exact.safetensors') && text.includes('可精确补齐'));
    assert(text.includes('Pack B') && text.includes('git clone'));
    assert(text.includes('ComfyUI 离线') && text.includes('需要确认') === false);
    assert(text.includes('有 1 个模型可按版本精确补齐') && text.includes('有 1 类节点缺失'));
    assert.equal(await page.evaluate(() => window.__restores.length), 0);
    ok('导入预览显示模型分类、节点安装计划与本机 blocker，尚未动作');
    await page.locator('[data-act="download-exact"]').click();
    await page.waitForFunction(() => document.querySelector('.bundle-confirm') !== null);
    assert((await page.locator('.bundle-dialog').innerText()).includes('候选与本地多份不会自动选择'));
    assert.equal(await page.evaluate(() => window.__restores.length), 0);
    await page.locator('[data-act="confirm-no"]').click();
    assert.equal(await page.evaluate(() => window.__restores.length), 0);
    assert((await page.locator('.bundle-dialog').innerText()).includes('已取消'));
    ok('关闭/取消确认不会下载或写文件');
    await page.locator('[data-act="download-exact"]').click();
    await page.locator('[data-act="confirm-yes"]').click();
    await page.waitForFunction(() => window.__restores.length === 1);
    const dl = await page.evaluate(() => window.__restores[0]);
    assert.equal(dl[1], '');
    assert.equal(dl[2], true);
    assert.equal(dl[3], true);
    assert.equal(dl[4], false);
    await page.waitForFunction(() => document.querySelector('.bundle-dialog').innerText.includes('已加入下载队列 2 项'));
    assert.equal(await page.evaluate(() => window.__downloaded), false);
    ok('确认后只通过迁移包复原接口补齐精确模型，不在前端直接下载');
    await page.locator('[data-act="save-workflow"]').click();
    await page.waitForFunction(() => document.querySelector('.bundle-confirm') !== null);
    await page.locator('[data-act="confirm-yes"]').click();
    await page.waitForFunction(() => window.__restores.length === 2);
    const save = await page.evaluate(() => window.__restores[1]);
    assert.equal(save[1], 'D:/out');
    assert.equal(save[3], false);
    assert.equal(save[4], true);
    await page.waitForFunction(() => document.querySelector('.bundle-dialog').innerText.includes('工作流已保存'));
    ok('保存工作流文件先选目录，再确认写入，且不夹带模型下载');
    await page.locator('[data-act="to-deps"]').click();
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.some((c) => c.method === 'resolve_model_dependencies'));
    assert.equal(await page.locator('.bundle-dialog').count(), 0);
    ok('候选/多份模型交给现有依赖面板，不自动选择');
    await page.evaluate(() => CftModelDeps.close());
    await page.locator('.dep-dialog').waitFor({ state: 'detached' });
    await page.evaluate(() => { switchPage('library'); CftBundle.openImport(); });
    await page.locator('.bundle-dialog').waitFor();
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.bundle-dialog').waitFor({ state: 'detached' });
    ok('迁移包面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' workflow bundle UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
