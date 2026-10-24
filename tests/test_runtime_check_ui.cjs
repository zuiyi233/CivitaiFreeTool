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
      api.call = async (method, ...args) => {
        if (method === 'workflow_model_matches') return JSON.stringify([]);
        if (method === 'workflow_runtime_check') return JSON.stringify(window.__rtFixture);
        if (method === 'resolve_model_dependencies') { window.__depCalls++; return JSON.stringify({ ok: true, items: (args[0] || []).map((r) => ({ ref: r.name || r.ref, name: r.name || r.ref, local: false, match: 'candidate', search_query: 'missing' })) }); }
        return original(method, ...args);
      };
      window.__rtFixture = null;
    });
    const rt = fixture();
    await page.evaluate(async (rt) => {
      window.__rtFixture = rt;
      switchPage('workflow');
      await wfRenderResult({ ok: true, file: 'landscape.png', source_path: 'D:/out/landscape.png', node_count: 0, nodes: [], models: [] });
    }, rt);
    await page.locator('#wfRuntime').waitFor();
    await page.locator('#wfRuntime').click();
    await page.locator('.insp-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.insp-dialog').innerText.includes('Pack B'));
    const text = await page.locator('.insp-dialog').innerText();
    assert(text.includes('自定义节点') && text.includes('B1') && text.includes('Pack B'));
    assert(text.includes('models 根') && text.includes('D:/ComfyUI/models') && text.includes('vae'));
    assert(text.includes('缺少/待确认') || text.includes('缺失 1'));
    ok('运行体检面板显示缺失节点包、未知节点、路径与警告');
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
