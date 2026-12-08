/* ComfyUI 运行状态浮层：队列/显存/版本、刷新只读、不可达说明与 AI 关闭。 */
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
const GB = 1024 ** 3;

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
    await page.evaluate((GB) => {
      const original = api.call.bind(api);
      window.__calls = { status: 0, logs: 0, writes: [] };
      window.__mode = 'ok';
      window.__status = {
        ok: true, reachable: true, url: 'http://127.0.0.1:8188', msg: '',
        queue: {
          ok: true,
          running: [{ id: 'p1-very-long-id', number: 2, nodes: 12,
                      models: ['model.safetensors'], outputs: 1 }],
          pending: [{ id: 'p2', number: 3, nodes: 4, models: [], outputs: null },
                    { id: 'p3', number: 4, nodes: 6, models: [], outputs: null }],
          counts: { running: 1, pending: 2 }, invalid: 0,
          truncated: { running: false, pending: false }, warnings: [],
        },
        stats: {
          ok: true,
          system: { comfyui_version: '0.3.40', python_version: '3.12.0',
                    ram_total: 64 * GB, ram_free: 16 * GB },
          devices: [{ name: 'NVIDIA RTX', type: 'cuda', index: 0,
                      vram_total: 24 * GB, vram_free: 8 * GB }],
          truncated: false, warnings: [],
        },
        errors: {}, warnings: ['测试夹具：只读'],
      };
      api.call = async (method, ...args) => {
        if (method === 'comfy_service_logs') {
          window.__calls.logs++;
          return JSON.stringify({ ok: true, path: 'D:/ComfyUI/comfyui.log',
            lines: ['Starting server', 'ERROR: node failed'] });
        }
        if (method === 'comfy_status') {
          window.__calls.status++;
          if (window.__mode === 'down') {
            return JSON.stringify({ ok: false, reachable: false, url: '', queue: {}, stats: {},
              errors: { queue: 'connection refused', stats: 'connection refused' },
              warnings: [], msg: 'ComfyUI 未连接：connection refused' });
          }
          return JSON.stringify(window.__status);
        }
        if (/^(lib_delete|lib_tag_save|lib_smart_album|lib_missing|model_archive|dl_action|remove_download)/.test(method)) {
          window.__calls.writes.push(method);
        }
        return original(method, ...args);
      };
    }, GB);

    await page.evaluate(() => window.CftComfyStatus.open());
    await page.locator('.cs-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.status === 1);
    await page.waitForFunction(() => document.querySelector('.cs-dialog').innerText.includes('NVIDIA RTX'));
    const text = await page.locator('.cs-dialog').innerText();
    assert(text.includes('运行中') && text.includes('排队中'));
    assert(text.includes('0.3.40') && text.includes('3.12.0'));
    assert(text.includes('16.0 GB / 24.0 GB') || text.includes('16 GB / 24 GB'));
    assert(text.includes('model.safetensors') && text.includes('12 个节点'));
    assert(text.includes('不提供取消、清队列'));
    assert(text.includes('测试夹具：只读'));
    ok('运行状态浮层展示队列、显存、版本与只读说明');

    await page.locator('[data-cs-act="logs"]').click();
    await page.waitForFunction(() => window.__calls.logs === 1);
    await page.waitForFunction(() => document.querySelector('.cs-logs'));
    const logText = await page.locator('.cs-logs').innerText();
    assert(logText.includes('Starting server') && logText.includes('ERROR: node failed'));
    assert((await page.locator('.cs-logs-wrap').innerText()).includes('comfyui.log'));
    ok('按需读取 ComfyUI 日志并展示尾部');

    await page.evaluate(() => { window.__mode = 'down'; });
    await page.locator('[data-cs-act="refresh"]').click();
    await page.waitForFunction(() => window.__calls.status === 2);
    await page.waitForFunction(() => document.querySelector('.cs-dialog').innerText.includes('ComfyUI 未连接'));
    const down = await page.locator('.cs-dialog').innerText();
    assert(down.includes('不会自动重试'));
    assert(!down.includes('NVIDIA RTX'));
    ok('不可达时显示原因，刷新只重发只读请求');

    assert.equal(await page.evaluate(() => window.__calls.writes.length), 0);
    ok('运行状态浮层不调用任何写操作');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.cs-dialog').waitFor({ state: 'detached' });
    ok('运行状态浮层可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' comfy status UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
