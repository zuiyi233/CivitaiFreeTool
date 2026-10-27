/* 工作流库真实浏览器回归：假桥、筛选、批量依赖与 AI 安全关闭。 */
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
function ok(s) { console.log('OK ' + s); passed++; }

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
      window.__libCalls = [];
      window.__folderCalls = [];
      window.__depsOptions = [];
      window.__prepOpened = [];
      window.__analyzed = [];
      window.__variantCalls = [];
      window.__variantData = {
        ok: true,
        groups: [{
          signature: 'sig1', count: 2, node_count: 3, edge_count: 2,
          classes: ['KSampler', 'SaveImage'], same_models: false,
          models: ['a.safetensors', 'b.safetensors'],
          model_diff: ['a.safetensors', 'b.safetensors'],
          members: [
            { path: 'D:/wf/one.json', title: 'one.json', source: 'directory',
              mtime: 1760000000, node_count: 3, edge_count: 2,
              models: ['a.safetensors', 'b.safetensors'] },
            { path: 'D:/wf/two.json', title: 'two.json', source: 'directory',
              mtime: 1750000000, node_count: 3, edge_count: 2,
              models: ['a.safetensors'] },
          ],
          truncated: false,
        }],
        totals: { files: 3, scanned: 3, groups: 1, grouped_files: 2, errors: 1 },
        truncated: { files: false, groups: false, members: false },
        errors: [], warnings: ['测试结构变体提示'],
      };
      const blocked = {
        path: "D:/wf/blocked.json", title: "blocked.json", source: "directory",
        mtime: 1760000000, node_count: 3, status: "blocked",
        models: { total: 1, local: 0, exact: 1, candidate: 0, ambiguous: 0,
          missing: [{ name: "exact.safetensors", match: "exact", model_id: "7", version_id: "99" }],
          refs: [{ name: "exact.safetensors", match: "exact", local: false,
                   model_id: "7", version_id: "99" }] },
        nodes: { missing: [{ class_type: "MissingNode", count: 1 }],
                 unknown: [], unknown_total: 0 },
        blockers: [{ code: "exact_models", count: 1, label: "有 1 个模型可按版本精确补齐" }],
        error: "",
      };
      const ready = {
        path: "D:/wf/ready.json", title: "ready.json", source: "history",
        mtime: 1750000000, node_count: 1, status: "ready",
        models: { total: 1, local: 1, exact: 0, candidate: 0, ambiguous: 0,
          missing: [], refs: [{ name: "local.safetensors", match: "local", local: true }] },
        nodes: { missing: [], unknown: [], unknown_total: 0 },
        blockers: [], error: "",
      };
      const unknown = {
        path: "D:/wf/unknown.json", title: "unknown.json", source: "directory",
        mtime: 1740000000, node_count: 1, status: "unknown",
        models: { total: 0, local: 0, exact: 0, candidate: 0, ambiguous: 0, missing: [], refs: [] },
        nodes: { missing: [], unknown: [{ class_type: "UnknownNode", count: 1, reason: "无法证明" }],
                 unknown_total: 1 },
        blockers: [], error: "",
      };
      const broken = {
        path: "D:/wf/broken.json", title: "broken.json", source: "directory",
        mtime: 1730000000, node_count: 0, status: "error",
        models: { total: 0, local: 0, exact: 0, candidate: 0, ambiguous: 0, missing: [], refs: [] },
        nodes: { missing: [], unknown: [], unknown_total: 0 },
        blockers: [], error: "JSON 解析失败",
      };
      const all = [blocked, ready, unknown, broken];
      window.__libItems = all;
      const response = (args) => {
        const [refresh, query, status, source, offset, limit] = args;
        let items = all.filter((item) => {
          if (status && item.status !== status) return false;
          if (source && item.source !== source) return false;
          if (query && !((item.title + " " + item.path + " " +
            (item.models.refs || []).map((r) => r.name).join(" ")).toLowerCase().includes(String(query).toLowerCase()))) return false;
          return true;
        });
        const start = Number(offset || 0), size = Number(limit || 200);
        return JSON.stringify({
          ok: true, items: items.slice(start, start + size), total: items.length,
          summary: { files: 4, ready: 1, blocked: 1, unknown: 1, error: 1,
            truncated: false, dirs: ["D:/ComfyUI/user/default/workflows"],
            warnings: ["扫描提示"], errors: [], scanned_at: 1760000000 },
          comfyui: { root: "D:/ComfyUI", url: "http://127.0.0.1:8188",
                     reachable: false, mode: "manager-map" },
          warnings: ["扫描提示"],
        });
      };
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'workflow_library') {
          window.__libCalls.push(args);
          return response(args);
        }
        if (method === 'open_folder_location') {
          window.__folderCalls.push(args[0]);
          return JSON.stringify({ ok: true });
        }
        if (method === 'workflow_variants') {
          window.__variantCalls.push(args[0]);
          return JSON.stringify(window.__variantData);
        }
        if (method === 'resolve_model_dependencies') {
          return JSON.stringify({ ok: true, items: [] });
        }
        return original(method, ...args);
      };
      if (window.CftPrepare) {
        window.CftPrepare.open = (p) => window.__prepOpened.push(p);
      }
      if (window.CftModelDeps) {
        window.CftModelDeps.open = (opts) => window.__depsOptions.push(opts);
      }
      window.wfAnalyze = (p) => window.__analyzed.push(p);
    });

    await page.locator('.nav-tab[data-page="workflow"]').click();
    await page.waitForFunction(() => document.querySelector('#page-workflow').classList.contains('active'));
    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 1);
    await page.waitForFunction(() => document.querySelectorAll('.wl-item').length === 4);
    assert.deepEqual(await page.evaluate(() => window.__libCalls[0]),
      [false, "", "", "", 0, 200]);
    const text = await page.locator('.wl-dialog').textContent();
    assert(/文件\s*4/.test(text), text);
    assert(/就绪\s*1/.test(text));
    assert(/未就绪\s*1/.test(text));
    assert(/未知\s*1/.test(text));
    assert(/失败\s*1/.test(text));
    assert(text.includes('ComfyUI：未连接'));
    assert(text.includes('blocked.json'));
    assert(text.includes('exact.safetensors'));
    assert(text.includes('MissingNode'));
    ok('工作流库打开：汇总、离线状态、缺失模型/节点可见');

    await page.locator('#wlStatus').selectOption('blocked');
    await page.waitForFunction(() => window.__libCalls.length === 2);
    assert.deepEqual(await page.evaluate(() => window.__libCalls[1]),
      [false, "", "blocked", "", 0, 200]);
    await page.waitForFunction(() => document.querySelectorAll('.wl-item').length === 1);
    assert((await page.locator('.wl-dialog').innerText()).includes('blocked.json'));
    await page.locator('#wlStatus').selectOption('');
    await page.waitForFunction(() => window.__libCalls.length === 3);
    await page.waitForFunction(() => document.querySelectorAll('.wl-item').length === 4);
    await page.locator('#wlQuery').fill('local');
    await page.waitForFunction(() => window.__libCalls.length === 4);
    await page.waitForFunction(() => document.querySelectorAll('.wl-item').length === 1);
    assert((await page.locator('.wl-dialog').innerText()).includes('ready.json'));
    ok('状态筛选与搜索都走 refresh=false，结果正确收敛');

    await page.locator('#wlQuery').fill('');
    await page.waitForFunction(() => window.__libCalls.length === 5);
    await page.waitForFunction(() => document.querySelectorAll('.wl-item').length === 4);
    await page.locator('#wlSelNone').click();
    await page.locator('[data-wl-check]').first().check();
    await page.locator('#wlMerge').click();
    await page.waitForFunction(() => window.__depsOptions.length === 1);
    const deps = await page.evaluate(() => window.__depsOptions[0]);
    assert.equal(deps.refs.length, 1);
    assert.equal(deps.refs[0].name, 'exact.safetensors');
    assert.equal(deps.refs[0].modelId, '7');
    assert.equal(deps.refs[0].modelVersionId, '99');
    assert.equal(await page.locator('.wl-dialog').count(), 0);
    ok('勾选后合并依赖交给既有依赖面板，关闭库面板');

    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 6);
    await page.locator('[data-wl-act="folder"]').first().click();
    await page.waitForFunction(() => window.__folderCalls.length === 1);
    assert.equal(await page.evaluate(() => window.__folderCalls[0]), 'D:/wf/blocked.json');
    ok('打开目录走既有路径入口');

    await page.locator('[data-wl-act="deps"]').first().click();
    await page.waitForFunction(() => window.__depsOptions.length === 2);
    assert.equal(await page.evaluate(() => window.__depsOptions[1].refs[0].name), 'exact.safetensors');
    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 7);
    await page.locator('[data-wl-act="prepare"]').first().click();
    await page.waitForFunction(() => window.__prepOpened.length === 1);
    assert.equal(await page.evaluate(() => window.__prepOpened[0]), 'D:/wf/blocked.json');
    ok('准备动作关闭库面板并交给一键准备');

    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 8);
    await page.locator('[data-wl-act="analyze"]').first().click();
    await page.waitForFunction(() => window.__analyzed.length === 1);
    assert.equal(await page.evaluate(() => window.__analyzed[0]), 'D:/wf/blocked.json');
    assert.equal(await page.locator('.wl-dialog').count(), 0);
    ok('分析动作关闭库面板并交给现有分析页');

    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 9);
    const before = await page.evaluate(() => window.__folderCalls.length + window.__depsOptions.length + window.__prepOpened.length);
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.wl-dialog').waitFor({ state: 'detached' });
    const after = await page.evaluate(() => window.__folderCalls.length + window.__depsOptions.length + window.__prepOpened.length);
    assert.equal(after, before);
    ok('AI 关闭工作流库不触发任何动作');

    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 10);
    await page.locator('[data-wl-view="variants"]').click();
    await page.waitForFunction(() => window.__variantCalls.length === 1);
    await page.waitForFunction(() => document.querySelector('.wl-dialog').innerText.includes('结构变体 1'));
    const varText = await page.locator('.wl-dialog').innerText();
    assert(varText.includes('模型不同'));
    assert(varText.includes('KSampler') && varText.includes('one.json'));
    assert(varText.includes('测试结构变体提示'));
    assert(!(await page.evaluate(() => window.__variantCalls[0])));
    ok('结构变体视图按图签名分组并显示模型差异');

    await page.locator('[data-wl-varact="deps"][data-group="0"][data-member="0"]').click();
    await page.waitForFunction(() => window.__depsOptions.length === 3);
    const varDeps = await page.evaluate(() => window.__depsOptions[2].refs.map((r) => r.name));
    assert.deepEqual(varDeps, ['a.safetensors', 'b.safetensors']);
    assert.equal(await page.locator('.wl-dialog').count(), 0);
    ok('结构变体成员依赖交给既有依赖面板');

    await page.locator('#wfLibrary').click();
    await page.locator('.wl-dialog').waitFor();
    await page.waitForFunction(() => window.__libCalls.length === 11);
    await page.locator('[data-wl-view="variants"]').click();
    await page.waitForFunction(() => window.__variantCalls.length === 2);
    await page.locator('[data-wl-varact="folder"][data-group="0"][data-member="0"]').click();
    await page.waitForFunction(() => window.__folderCalls.length === 2);
    assert.equal(await page.evaluate(() => window.__folderCalls[1]), 'D:/wf/one.json');
    await page.locator('[data-wl-varact="refresh"]').click();
    await page.waitForFunction(() => window.__variantCalls.length === 3);
    assert.equal(await page.evaluate(() => window.__variantCalls[2]), true);
    ok('结构变体成员打开目录与刷新都走只读入口');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.wl-dialog').waitFor({ state: 'detached' });
    ok('结构变体视图可被 AI 安全关闭');

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' workflow library UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
