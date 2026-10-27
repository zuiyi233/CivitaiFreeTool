/* 资源详情「来源工作流」：只读匹配结果、空状态、跳转与 AI 关闭。 */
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
const detail = (over) => Object.assign({
  id: 7, ok: true, filename: 'out.png', path: 'D:/out/out.png', ext: '.png', kind: 'image',
  has_meta: true, size: 100, mtime: 1760000000, added_at: 1760000000,
  models: ['foo.safetensors'], loras: [], tags: [], note: '',
  url_local: 'file:///D:/out/out.png', url_http: '', preview: '',
  extra: { graph: 'api', graph_nodes: 2 },
}, over || {});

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
      window.__wmCalls = [];
      window.__wfSeq = [];
      window.__wm = {
        ok: true, reason: "", threshold: 0.6, uncertain: false, tied_total: 1,
        considered: 2, workflows_scanned: 2,
        media: { node_count: 2, graph_nodes: 2, models: ["foo.safetensors"] },
        matches: [{
          title: "风格工作流", path: "D:/wf/style.json", score: 1,
          shared_count: 2, workflow_nodes: 2, shared_models: ["foo.safetensors"],
          missing: [], uncertain: false,
        }],
        warnings: [],
      };
      api.call = async (method, ...args) => {
        if (method === "media_workflow_match") { window.__wmCalls.push(args); return JSON.stringify(window.__wm); }
        if (method === "workflow_library") {
          return JSON.stringify({ ok: true, items: [], total: 0, summary: {}, comfyui: {} });
        }
        return original(method, ...args);
      };
      window.wfAnalyze = (p) => window.__wfSeq.push(p);
    });
    const render = (over) => page.evaluate((d) => {
      lib.detail = d;
      document.getElementById("detailPanel").innerHTML = libDetailHtml(d);
      document.getElementById("detailMask").style.display = "flex";
    }, detail(over));

    await render();
    await page.locator('#detailPanel [data-lib-act="match-workflow"]').click();
    await page.waitForFunction(() => window.__wmCalls.length === 1);
    await page.waitForFunction(() => document.querySelector("#libWorkflowMatch").innerText.includes("风格工作流"));
    assert.deepEqual(await page.evaluate(() => window.__wmCalls[0]), [7, 5]);
    let text = await page.locator("#libWorkflowMatch").innerText();
    assert(text.includes("共享 2/2 节点") && text.includes("100%"));
    assert(text.includes("模型重合 foo.safetensors"));
    assert(text.includes("只读匹配") && text.includes("阈值 60%"));
    ok("来源工作流显示匹配分数、共享节点与模型重合");

    await page.evaluate(() => {
      window.__wm = {
        ok: true, reason: "", threshold: 0.6, uncertain: true, tied_total: 2,
        considered: 2, workflows_scanned: 2,
        media: { node_count: 2, graph_nodes: 2, models: [] },
        matches: [
          { title: "A", path: "D:/wf/a.json", score: 1, shared_count: 2, workflow_nodes: 2,
            shared_models: [], missing: [], uncertain: true },
          { title: "B", path: "D:/wf/b.json", score: 1, shared_count: 2, workflow_nodes: 2,
            shared_models: [], missing: [], uncertain: true },
        ],
        warnings: [],
      };
    });
    await render();
    await page.locator('#detailPanel [data-lib-act="match-workflow"]').click();
    await page.waitForFunction(() => document.querySelector("#libWorkflowMatch").innerText.includes("无法唯一确定来源"));
    text = await page.locator("#libWorkflowMatch").innerText();
    assert.equal((text.match(/不确定/g) || []).length >= 2, true);
    ok("最高分并列时全部列出并标记不确定");

    await page.locator('#libWorkflowMatch [data-lib-wm="analyze"]').first().click();
    await page.waitForFunction(() => window.__wfSeq.length === 1);
    assert.equal(await page.evaluate(() => window.__wfSeq[0]), "D:/wf/a.json");
    ok("匹配结果可跳到既有工作流分析");

    await render();
    await page.evaluate(() => {
      window.__wm = {
        ok: true, reason: "", threshold: 0.6, uncertain: false, tied_total: 1,
        considered: 1, workflows_scanned: 1,
        media: { node_count: 2, graph_nodes: 2, models: [] },
        matches: [{ title: "风格工作流", path: "D:/wf/style.json", score: 1,
                    shared_count: 2, workflow_nodes: 2, shared_models: [], missing: [],
                    uncertain: false }],
        warnings: [],
      };
    });
    await page.locator('#detailPanel [data-lib-act="match-workflow"]').click();
    await page.waitForFunction(() => document.querySelector("#libWorkflowMatch").innerText.includes("风格工作流"));
    await page.locator('#libWorkflowMatch [data-lib-wm="library"]').first().click();
    await page.locator(".wl-dialog").waitFor();
    assert.equal(await page.locator("#wlQuery").inputValue(), "风格工作流");
    ok("可在工作流库中按标题定位来源");

    await page.evaluate(() => CftOverlays.dismiss(["dialogs"]));
    await page.locator(".wl-dialog").waitFor({ state: "detached" });
    ok("跳转打开的工作流库可被 AI 安全关闭");

    await page.evaluate(() => {
      window.__wm = { ok: true, reason: "no_metadata", matches: [], media: { node_count: 0, graph_nodes: 0, models: [] }, warnings: [] };
    });
    await render();
    await page.locator('#detailPanel [data-lib-act="match-workflow"]').click();
    await page.waitForFunction(() => document.querySelector("#libWorkflowMatch").innerText.includes("没有可用的内嵌工作流"));
    ok("无元数据时明确说明原因");

    await page.evaluate(() => {
      window.__wm = { ok: true, reason: "below_threshold", considered: 9, matches: [],
                      media: { node_count: 2, graph_nodes: 2, models: [] }, warnings: [] };
    });
    await render();
    await page.locator('#detailPanel [data-lib-act="match-workflow"]').click();
    await page.waitForFunction(() => document.querySelector("#libWorkflowMatch").innerText.includes("没有节点覆盖达到阈值"));
    text = await page.locator("#libWorkflowMatch").innerText();
    assert(text.includes("已比较 9 个工作流"));
    ok("低于阈值时不猜来源");

    await render({ has_meta: false });
    assert(await page.locator('#detailPanel [data-lib-act="match-workflow"]').isDisabled());
    ok("无元数据的产出禁用来源匹配按钮");
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok("无前端异常");
    console.log("PASS " + passed + " media workflow match UI checks");
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
