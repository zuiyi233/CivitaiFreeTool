/* 运行体检面板：假桥真实 Chromium，不启动 ComfyUI、不执行节点。 */
const fs = require('node:fs'), http = require('node:http'), path = require('node:path'), assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const root = path.resolve(__dirname, '..'), web = path.join(root, 'web');
const source = fs.readFileSync(path.join(__dirname, 'test_ui_preferences.cjs'), 'utf8').replace(/\r\n/g, '\n');
const begin = source.indexOf('await page.addInitScript(') + 'await page.addInitScript('.length;
const end = source.indexOf('\n    });\n    const url', begin) + 6;
const init = eval('(' + source.slice(begin, end) + ')');
const server = http.createServer((req, res) => {
  const p = path.resolve(web, '.' + decodeURIComponent(new URL(req.url, 'http://localhost').pathname === '/' ? '/index.html' : new URL(req.url, 'http://localhost').pathname));
  if (!p.startsWith(web + path.sep)) { res.writeHead(403).end(); return; }
  fs.readFile(p, (e, b) => {
    if (e) { res.writeHead(404).end(); return; }
    res.setHeader('Content-Type', p.endsWith('.js') ? 'application/javascript' : p.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(b);
  });
});
let passed = 0;
const ok = (s) => { console.log('OK ' + s); passed++; };
const fixture = () => ({
  ok: true,
  workflow: { file: 'landscape.png', path: 'D:/out/landscape.png', node_count: 3 },
  comfyui: { root: 'D:/ComfyUI', url: 'http://127.0.0.1:8188', reachable: false, mode: 'manager-map', available_count: 5 },
  nodes: { mode: 'manager-map', required: 3, missing: [{ class_type: 'B1', count: 1, packs: [{ title: 'Pack B', url: 'https://github.com/a/b' }] }], unknown: [{ class_type: 'CoreNode', count: 1, reason: '离线' }], unknown_total: 1, ignored: ['Reroute'] },
  environment: {
    coverage: { mode: 'manager-map', root: 'D:/ComfyUI', online: false, manager_map: true, log: 'D:/ComfyUI/comfyui.log', log_found: true },
    summary: { installed: 2, disabled: 1, missing_packs: 1, missing_classes: 1, disabled_classes: 1, unknown_classes: 1, conflicts: 1, load_errors: 1 },
    packs: [{ name: 'pack-a', title: 'Pack A', requirements: ['torch>=2'], requirements_status: 'declared', commit: 'abc1234', disabled: false, nodes_count: 2 }],
    missing_packs: [{ title: 'Pack B', repo: 'https://github.com/a/b', classes: ['B1'], required_by: 1, requirements: [], requirements_status: 'unknown', install_hint: 'git clone https://github.com/a/b <ComfyUI>/custom_nodes/b' }],
    missing: [{ class_type: 'B1', count: 1, packs: [], reason: '离线无法证明' }],
    disabled_classes: [{ class_type: 'D1', count: 1, packs: [{ title: 'Pack D' }], reason: '节点包已安装但被禁用' }],
    conflicts: [{ class_type: 'A1', packs: [{ title: 'Pack A' }, { title: 'Pack C' }] }],
    load_errors: [{ pack: 'pack-a', pack_title: 'Pack A', reason: 'ModuleNotFoundError: No module named torch' }],
    warnings: [],
  },
  models: { total: 1, local: 0, exact: 0, candidate: 1, ambiguous: 0, items: [{ ref: 'missing.safetensors', name: 'missing.safetensors', local: false, match: 'candidate', search_query: 'missing' }] },
  paths: { models_root: 'D:/ComfyUI/models', exists: true, writable: true, type_dirs: ['loras'], type_dirs_missing: ['vae'] },
  warnings: ['ComfyUI 未连接'], checked_at: 1,
});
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
      window.__depCalls = 0;
      window.__rtCalls = 0;
      window.__baselineCalls = [];
      window.confirmBox = async () => true;
      window.__copied = '';
      window.__copyText = async (text) => { window.__copied = String(text || ''); return true; };
      api.call = async (method, ...args) => {
        if (method === 'workflow_model_matches') return JSON.stringify([]);
        if (method === 'workflow_runtime_check') {
          window.__rtCalls++;
          return JSON.stringify(window.__rtCalls > 1 && window.__rtRefreshFixture
            ? window.__rtRefreshFixture : window.__rtFixture);
        }
        if (method === 'node_environment_baseline') {
          window.__baselineCalls.push(args);
          return { ok: true, msg: args[0] === 'save' ? '节点基线已保存' : '节点基线已清除' };
        }
        if (method === 'resolve_model_dependencies') { window.__depCalls++; return JSON.stringify({ ok: true, items: (args[0] || []).map((r) => ({ ref: r.name || r.ref, name: r.name || r.ref, local: false, match: 'candidate', search_query: 'missing' })) }); }
        return original(method, ...args);
      };
      window.__rtFixture = null;
      window.__rtRefreshFixture = null;
    });
    const rt = fixture();
    rt.baseline = {
      configured: true, saved_at: 1760000000, comfy_root: 'D:/ComfyUI', warnings: [],
      drift: { changed: 2, baseline_count: 1, current_count: 1,
        added: [], removed: [], version_changed: [], requirements_changed: [],
        commit_changed: [{ key: 'a/b', title: 'Pack A', from: 'abc1234', to: 'def5678' }],
        disabled_changed: [{ key: 'c/d', title: 'Pack B', from: false, to: true }] },
    };
    await page.evaluate(async (rt) => {
      window.__rtFixture = rt;
      switchPage('workflow');
      await wfRenderResult({ ok: true, file: 'landscape.png', source_path: 'D:/out/landscape.png', node_count: 0, nodes: [], models: [] });
    }, rt);
    await page.locator('#wfRuntime').waitFor();
    await page.locator('#wfRuntime').click();
    await page.locator('.insp-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.insp-dialog').innerText.includes('Pack B'));
    await page.evaluate(() => document.querySelectorAll('.insp-dialog details').forEach((d) => { d.open = true; }));
    const text = await page.locator('.insp-dialog').innerText();
    assert(text.includes('自定义节点') && text.includes('B1') && text.includes('Pack B'));
    assert(text.includes('节点环境') && text.includes('缺包 1') && text.includes('git clone'));
    assert(text.includes('重复 class 冲突') && text.includes('Pack A / Pack C'));
    assert(text.includes('已安装但被禁用的节点') && text.includes('D1'));
    assert(text.includes('日志加载失败') && text.includes('ModuleNotFoundError'));
    assert(text.includes('models 根') && text.includes('D:/ComfyUI/models') && text.includes('vae'));
    assert(text.includes('缺少/待确认') || text.includes('缺失 1'));
    ok('运行体检面板显示缺失节点包、节点环境、冲突/日志、路径与警告');
    await page.locator('#rtNodePlan').click();
    await page.waitForFunction(() => window.__copied.includes('节点安装清单'));
    assert((await page.evaluate(() => window.__copied)).includes('Pack B'));
    ok('节点安装清单可复制，包含缺包与安装命令');
    await page.evaluate((rt) => {
      window.__rtRefreshFixture = {
        ...rt,
        environment: { ...rt.environment, summary: { ...rt.environment.summary, missing_packs: 0, missing_classes: 0 }, missing_packs: [], missing: [] },
      };
    }, rt);
    await page.locator('#rtNodeRefresh').click();
    await page.waitForFunction(() => document.querySelector('.insp-dialog').innerText.includes('缺包 0'));
    assert.equal(await page.evaluate(() => window.__rtCalls), 2);
    ok('安装后复检重新读取环境并刷新结论');
    const baseText = await page.locator('.insp-dialog').innerText();
    assert(baseText.includes('节点基线与漂移') && baseText.includes('2 项变化'));
    assert(baseText.includes('commit 变化') && baseText.includes('Pack A'));
    assert(baseText.includes('禁用状态') && baseText.includes('Pack B'));
    await page.locator('#rtNodeBaseline').click();
    await page.waitForFunction(() => window.__baselineCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__baselineCalls[0]), ['save', false]);
    await page.waitForFunction(() => window.__rtCalls === 3);
    await page.locator('#rtNodeBaselineClear').click();
    await page.waitForFunction(() => window.__baselineCalls.length === 2);
    assert.deepEqual(await page.evaluate(() => window.__baselineCalls[1]), ['clear', false]);
    await page.waitForFunction(() => window.__rtCalls === 4);
    ok('节点基线可保存/清除，均需确认并刷新漂移');
    await page.locator('#rtModels').click();
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => window.__depCalls === 1);
    assert.equal(await page.locator('.dep-dialog').count(), 1);
    await page.evaluate(() => CftModelDeps.close());
    await page.locator('.insp-dialog').waitFor();
    ok('模型缺失可交给现有依赖面板，不自动下载');
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.insp-dialog').waitFor({ state: 'detached' });
    ok('运行体检面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' runtime check UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
