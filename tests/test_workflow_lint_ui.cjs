/* 工作流静态体检视图：问题分组、计数、解析失败、刷新与 AI 关闭。 */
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
      window.__calls = { lint: 0, args: [], writes: [] };
      window.__mode = 'ok';
      window.__lint = {
        ok: true,
        files: [{
          path: 'D:/wf/bad.json', title: 'bad.json', source: 'directory',
          mtime: 1760000000, node_count: 5, edge_count: 3,
          counts: { error: 2, warning: 1, info: 1 },
          issues: [
            { severity: 'error', code: 'duplicate_node_id', message: '节点 id 重复出现：2',
              node_class: 'KSampler', node_id: '2' },
            { severity: 'error', code: 'dangling_link', message: '连线引用了不存在的目标节点 99',
              node_class: 'SaveImage', node_id: '99' },
            { severity: 'warning', code: 'absolute_path', message: '控件值包含绝对路径',
              node_class: 'SaveImage', node_id: '4' },
            { severity: 'info', code: 'empty_prompt', message: '提示词节点的文本为空',
              node_class: 'CLIPTextEncode', node_id: '2' },
          ],
          truncated: false,
        }],
        errors: [{ path: 'D:/wf/broken.json', title: 'broken.json', error: 'JSON 解析失败' }],
        totals: { files: 3, clean: 1, with_issues: 1, error: 2, warning: 1, info: 1, parse_errors: 1 },
        truncated: false,
        warnings: ['测试体检提示'],
      };
      api.call = async (method, ...args) => {
        if (method === 'workflow_library') {
          return JSON.stringify({ ok: true, items: [], total: 0, summary: {},
            comfyui: {}, warnings: [] });
        }
        if (method === 'workflow_lint') {
          window.__calls.lint++;
          window.__calls.args.push(args);
          if (window.__mode === 'empty') {
            return JSON.stringify({ ok: true, files: [], errors: [],
              totals: { files: 2, clean: 2, with_issues: 0, error: 0, warning: 0, info: 0, parse_errors: 0 },
              truncated: false, warnings: [] });
          }
          if (window.__mode === 'error') {
            return JSON.stringify({ ok: false, msg: '工作流静态体检失败：boom',
              files: [], errors: [], totals: {}, truncated: false, warnings: [] });
          }
          return JSON.stringify(window.__lint);
        }
        if (/^(lib_delete|lib_tag_save|lib_smart_album|lib_missing|model_archive|dl_action|workflow_save)/.test(method)) {
          window.__calls.writes.push(method);
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.CftWorkflowLibrary.open());
    await page.locator('.wl-dialog').waitFor();
    await page.locator('[data-wl-view="lint"]').click();
    await page.waitForFunction(() => window.__calls.lint === 1);
    await page.waitForFunction(() => document.querySelector('.wl-dialog').innerText.includes('bad.json'));
    const details = page.locator('.wl-lint-errors summary');
    if (await details.count()) await details.click();
    const text = await page.locator('.wl-dialog').innerText();
    assert(text.includes('静态体检') && text.includes('bad.json'));
    assert(text.includes('错误 2') && text.includes('警告 1') && text.includes('提示 1'));
    assert(text.includes('duplicate_node_id') && text.includes('dangling_link'));
    assert(text.includes('absolute_path') && text.includes('empty_prompt'));
    assert(text.includes('broken.json') && text.includes('JSON 解析失败'));
    assert(text.includes('测试体检提示') && text.includes('不代表工作流一定能运行'));
    ok('静态体检视图展示汇总、问题与解析失败');

    await page.locator('[data-wl-lintact="refresh"]').click();
    await page.waitForFunction(() => window.__calls.lint === 2);
    assert.deepEqual(await page.evaluate(() => window.__calls.args[1]), [true]);
    ok('重新体检带 refresh 参数');

    await page.evaluate(() => { window.__mode = 'empty'; });
    await page.locator('[data-wl-lintact="refresh"]').click();
    await page.waitForFunction(() => window.__calls.lint === 3);
    await page.waitForFunction(() => document.querySelector('.wl-dialog').innerText.includes('没有发现结构问题'));
    ok('无问题文件显示空态');

    await page.evaluate(() => { window.__mode = 'error'; });
    await page.locator('[data-wl-lintact="refresh"]').click();
    await page.waitForFunction(() => window.__calls.lint === 4);
    await page.waitForFunction(() => document.querySelector('.wl-dialog').innerText.includes('boom'));
    assert((await page.locator('.wl-dialog').innerText()).includes('重试'));
    ok('体检失败显示错误与重试入口');

    assert.equal(await page.evaluate(() => window.__calls.writes.length), 0);
    ok('静态体检不调用任何写操作');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.wl-dialog').waitFor({ state: 'detached' });
    ok('工作流库可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' workflow lint UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
