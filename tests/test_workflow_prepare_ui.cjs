/* 一键准备面板的真实浏览器回归：假桥、只读计划、确认后才下载。 */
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
      window.__prepCalls = [];
      window.__prepDownloads = [];
      window.__depResolves = [];
      const plan = {
        ok: true, ready: false, checked_at: 1760000000,
        workflow: { file: "a.json", node_count: 5, has_file: true },
        models: { total: 3, local: 1, exact: 1, candidate: 1, ambiguous: 0, items: [
          { ref: "local.safetensors", name: "local.safetensors", local: true, match: "local" },
          { ref: "exact.safetensors", name: "exact.safetensors", local: false, match: "exact",
            model_id: 7, version_id: 99, file_ids: [3], can_download: true,
            download: { model_id: "7", version_id: "99", file_ids: ["3"], name: "exact.safetensors" } },
          { ref: "candidate.safetensors", name: "candidate.safetensors", local: false,
            match: "candidate", search_query: "candidate" },
        ] },
        nodes: { mode: "manager-map", required: 3,
                 missing: [{ class_type: "B1", count: 1 }], unknown: [], unknown_total: 0 },
        environment: { summary: { missing_packs: 1 },
          missing_packs: [{ title: "Pack B", repo: "https://github.com/a/b", classes: ["B1"] }],
          conflicts: [], load_errors: [] },
        paths: { comfy_root: "D:/ComfyUI", models_root: "D:/ComfyUI/models",
                 exists: true, writable: true, type_dirs: ["loras"], type_dirs_missing: [],
                 ok: true, warnings: [] },
        recipe: { schema_version: 1,
          models: [{ name: "local.safetensors" },
                   { name: "exact.safetensors", model_id: "7", version_id: "99" },
                   { name: "candidate.safetensors" }],
          nodes: [{ class_type: "B1" }, { class_type: "CoreNode" }] },
        blockers: [
          { code: "exact_models", count: 1, action: "download_exact",
            label: "有 1 个模型可按版本精确补齐" },
          { code: "missing_models", count: 1, action: "open_dependency_panel",
            label: "有 1 个模型需要选择版本或候选" },
          { code: "missing_nodes", count: 1, action: "open_node_environment",
            label: "有 1 类节点缺失" },
          { code: "comfyui_offline", count: 1, action: "refresh_runtime",
            label: "ComfyUI 未连接，无法确认节点是否齐全" },
        ],
        actions: [
          { id: "download_exact", label: "补齐可确定模型", api: "download_model_dependencies" },
          { id: "open_deps", label: "检查候选/多份模型", api: "resolve_model_dependencies" },
          { id: "open_nodes", label: "查看节点安装计划", api: "node_environment" },
          { id: "export_bundle", label: "导出迁移包", api: "export_workflow_bundle" },
          { id: "open_runtime", label: "查看运行体检", api: "workflow_runtime_check" },
        ],
        warnings: ["离线无法确认节点"],
      };
      window.__prepPlan = plan;
      const ready = Object.assign({}, plan, {
        ready: true, blockers: [], warnings: [],
        models: Object.assign({}, plan.models, { local: 3, exact: 0, candidate: 0,
          items: [plan.models.items[0]] }),
        nodes: Object.assign({}, plan.nodes, { missing: [] }),
        environment: Object.assign({}, plan.environment, { missing_packs: [] }),
        actions: plan.actions.filter((a) => a.id !== "download_exact" && a.id !== "open_deps" && a.id !== "open_nodes"),
      });
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'workflow_prepare') {
          window.__prepCalls.push(args);
          return args[1] === true ? ready : plan;
        }
        if (method === 'download_model_dependencies') {
          window.__prepDownloads.push(args[0]);
          return JSON.stringify({ ok: true, items: [{ ok: true, msg: "已加入队列" }] });
        }
        if (method === 'resolve_model_dependencies') {
          window.__depResolves.push(args[0]);
          const refs = Array.isArray(args[0]) ? args[0] : [];
          return JSON.stringify({ ok: true, count: refs.length, items: refs.map((r, i) => ({
            ref: r.name || "", name: r.name || "", local: i !== 2,
            match: i === 2 ? "candidate" : "local", search_query: r.name || "",
          })) });
        }
        if (method === 'workflow_runtime_check') {
          return JSON.stringify({ ok: true, workflow: { file: "a.json", node_count: 5 },
            comfyui: { reachable: true, root: "D:/ComfyUI", url: "http://127.0.0.1:8188", mode: "object_info" },
            nodes: { missing: [], unknown: [] }, environment: { missing_packs: [], conflicts: [], load_errors: [] },
            models: { total: 3, local: 3, exact: 0, candidate: 0, ambiguous: 0, items: [] },
            paths: { models_root: "D:/ComfyUI/models", exists: true, writable: true,
                     type_dirs: [], type_dirs_missing: [] }, warnings: [] });
        }
        if (method === 'export_workflow_bundle') {
          return JSON.stringify({ ok: false, msg: "fixture 不导出" });
        }
        return original(method, ...args);
      };
    });

    // 1) 工作流结果的「一键准备」入口：只读计划与阻塞项
    await page.locator('.nav-tab[data-page="workflow"]').click();
    await page.waitForFunction(() => document.querySelector('#page-workflow').classList.contains('active'));
    await page.evaluate(() => wfRenderResult({
      source_path: 'D:/out/a.json', file: 'a.json', node_count: 0,
      nodes: [], models: [], has_workflow: true,
    }));
    await page.locator('#wfPrepare').click();
    await page.locator('.prep-dialog').waitFor();
    await page.waitForFunction(() => window.__prepCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__prepCalls[0]), ['D:/out/a.json', false]);
    const planText = await page.locator('.prep-dialog').innerText();
    assert(planText.includes('未就绪'));
    assert(planText.includes('有 1 个模型可按版本精确补齐'));
    assert(planText.includes('缺失节点 1 类'));
    assert(planText.includes('Pack B'));
    assert(planText.includes('离线无法确认节点'));
    assert.equal(await page.evaluate(() => window.__prepDownloads.length), 0);
    ok('工作流结果打开只读计划：阻塞项/节点/警告都可见，零下载');

    // 2) 精确补齐：确认前零动作，确认后只提交精确项
    await page.locator('[data-prep-act="download_exact"]').click();
    await page.locator('.prep-confirm').waitFor();
    assert.equal(await page.evaluate(() => window.__prepDownloads.length), 0);
    await page.locator('.prep-yes').click();
    await page.waitForFunction(() => window.__prepDownloads.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__prepDownloads[0]),
      [{ model_id: '7', version_id: '99', file_ids: ['3'], name: 'exact.safetensors' }]);
    assert((await page.locator('.prep-dialog').innerText()).includes('已提交下载'));
    ok('补齐可确定模型二次确认后才提交，负载只含精确版本/file_id');

    // 3) 打开依赖面板：关闭计划，交给现有面板
    await page.locator('[data-prep-act="open_deps"]').click();
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => window.__depResolves.length === 1);
    assert.equal(await page.locator('.prep-dialog').count(), 0);
    const refs = await page.evaluate(() => window.__depResolves[0].map((r) => r.name));
    assert.deepEqual(refs, ['local.safetensors', 'exact.safetensors', 'candidate.safetensors']);
    await page.evaluate(() => CftModelDeps.close());
    ok('候选模型动作打开既有依赖面板，不复制下载实现');

    // 4) 刷新计划：refresh=true，ready/blocker 同步更新
    await page.evaluate(() => CftPrepare.open('D:/out/a.json'));
    await page.locator('.prep-dialog').waitFor();
    await page.waitForFunction(() => window.__prepCalls.length === 2);
    assert.deepEqual(await page.evaluate(() => window.__prepCalls[1]), ['D:/out/a.json', false]);
    await page.locator('[data-prep-act="refresh"]').click();
    await page.waitForFunction(() => window.__prepCalls.length === 3);
    assert.deepEqual(await page.evaluate(() => window.__prepCalls[2]), ['D:/out/a.json', true]);
    await page.waitForFunction(() => document.querySelector('.prep-dialog')?.innerText.includes('就绪'));
    const readyText = await page.locator('.prep-dialog').innerText();
    assert(!readyText.includes('未就绪'));
    assert(!readyText.includes('ComfyUI 未连接'));
    assert.equal(await page.locator('[data-prep-act="download_exact"]').count(), 0);
    ok('刷新计划使用 refresh=true，ready 与动作随结果更新');

    // 5) 重新分析同一文件 → 自动刷新；不同文件 → 关闭旧计划
    await page.evaluate(() => CftPrepare.onWorkflowAnalyzed('D:/out/a.json'));
    await page.waitForFunction(() => window.__prepCalls.length === 4);
    assert.equal(await page.evaluate(() => window.__prepCalls[3][1]), true);
    await page.evaluate(() => CftPrepare.onWorkflowAnalyzed('D:/out/b.json'));
    await page.locator('.prep-dialog').waitFor({ state: 'detached' });
    ok('重新分析同一文件刷新计划，换文件关闭旧计划');

    // 6) AI 安全关闭：关闭不补确认、不下载
    await page.evaluate(() => CftPrepare.open('D:/out/a.json'));
    await page.locator('.prep-dialog').waitFor();
    await page.waitForFunction(() => window.__prepCalls.length === 5);
    const downloadsBefore = await page.evaluate(() => window.__prepDownloads.length);
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.prep-dialog').waitFor({ state: 'detached' });
    assert.equal(await page.evaluate(() => window.__prepDownloads.length), downloadsBefore);
    ok('一键准备登记为可安全关闭，关闭不触发任何执行动作');

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' workflow prepare UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
