/* ComfyUI 生成历史浮层：只读运行状态/模型/输出、刷新与不可达说明、AI 关闭。 */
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
      window.__calls = { history: 0, thumbs: 0, writes: [] };
      window.__mode = 'ok';
      window.__history = {
        ok: true, reachable: true, url: 'http://127.0.0.1:8188',
        output_dir: 'D:/ComfyUI/output',
        runs: [{
          id: 'p1', status: 'success', started_at: 1700000000, duration_ms: 1200,
          error: '', models: ['model.safetensors'],
          outputs: [{ filename: 'a.png', subfolder: 'sub', path: 'D:/ComfyUI/output/sub/a.png',
                      exists: true, media_id: 7, kind: 'images' }],
          output_count: 1, missing_outputs: 0,
        }, {
          id: 'p2', status: 'error', started_at: 1699990000, duration_ms: null,
          error: 'CUDA out of memory', models: [], outputs: [],
          output_count: 0, missing_outputs: 0,
        }],
        totals: { runs: 2, success: 1, error: 1, interrupted: 0, unknown: 0,
                  outputs: 1, missing_outputs: 0 },
        warnings: ['测试夹具：只读'],
      };
      api.call = async (method, ...args) => {
        if (method === 'comfy_history') {
          window.__calls.history++;
          if (window.__mode === 'down') {
            return JSON.stringify({ ok: false, reachable: false, runs: [], totals: {},
              msg: 'ComfyUI 未连接：connection refused', warnings: [] });
          }
          return JSON.stringify(window.__history);
        }
        if (method === 'lib_get_thumbs') { window.__calls.thumbs++; return '{}'; }
        if (/^(lib_delete|lib_tag_save|lib_smart_album|lib_missing|model_archive)/.test(method)) {
          window.__calls.writes.push(method);
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.CftComfyHistory.open());
    await page.locator('.ch-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.history === 1);
    await page.waitForFunction(() => document.querySelector('.ch-dialog').innerText.includes('CUDA out of memory'));
    const text = await page.locator('.ch-dialog').innerText();
    assert(text.includes('成功') && text.includes('失败'));
    assert(text.includes('1.2 秒') && text.includes('model.safetensors'));
    assert(text.includes('已在资源库 #7') && text.includes('测试夹具：只读'));
    assert(text.includes('ComfyUI：http://127.0.0.1:8188'));
    ok('历史浮层展示成功/失败、耗时、模型、输出入库状态与告警');

    await page.evaluate(() => { window.__mode = 'down'; });
    await page.locator('[data-ch-act="refresh"]').click();
    await page.waitForFunction(() => window.__calls.history === 2);
    await page.waitForFunction(() => document.querySelector('.ch-dialog').innerText.includes('ComfyUI 未连接'));
    assert((await page.locator('.ch-dialog').innerText()).includes('不会自动重试'));
    ok('不可达时显示原因，且刷新只重发只读请求');

    assert.equal(await page.evaluate(() => window.__calls.writes.length), 0);
    ok('历史浮层不调用任何写操作');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.ch-dialog').waitFor({ state: 'detached' });
    ok('生成历史浮层可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' comfy history UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
