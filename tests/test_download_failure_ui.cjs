/* 下载失败诊断浮层：历史入口、分类汇总、脱敏错误、刷新、空态与 AI 关闭。 */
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
      window.__calls = { report: 0, writes: [] };
      window.__mode = 'ok';
      window.__report = {
        ok: true,
        failures: [{
          id: 't1', filename: 'model.safetensors', model_name: '模型 A',
          model_id: '7', version_id: '9', size: 1048576, finished_at: 1700000000,
          category: 'network', label: '网络中断或超时', cause: '连接被掐断、超时或代理不稳定。',
          suggestion: '检查代理与网络后重试。', retryable: true,
          error: '网络中断 https://civitai.com/api',
        }, {
          id: 't2', filename: 'old.ckpt', model_name: '', model_id: '', version_id: '',
          size: 0, finished_at: 1699990000, category: 'http_403', label: '无权限或被拒绝',
          cause: '账号无权限、地区限制或请求被拦截。',
          suggestion: '确认账号权限与 C 站限制；不要反复重试。', retryable: false,
          error: 'HTTP 403: Forbidden',
        }],
        summary: { network: 1, http_403: 1 },
        totals: { failures: 2, analyzed: 2, returned: 2, ignored: 0, truncated: false },
        truncated: false, warnings: [],
      };
      api.call = async (method, ...args) => {
        if (method === 'get_download_history') return JSON.stringify({ items: [], error: '' });
        if (method === 'dl_failure_report') {
          window.__calls.report++;
          if (window.__mode === 'empty') {
            return JSON.stringify({ ok: true, failures: [], summary: {},
              totals: { failures: 0, analyzed: 0, returned: 0, ignored: 2, truncated: false },
              truncated: false, warnings: [] });
          }
          if (window.__mode === 'error') {
            return JSON.stringify({ ok: false, msg: '下载历史保存损坏', failures: [],
              summary: {}, totals: {}, truncated: false, warnings: [] });
          }
          return JSON.stringify(window.__report);
        }
        if (/^(lib_delete|lib_tag_save|lib_smart_album|lib_missing|model_archive|dl_action|remove_download_history|retry_task)/.test(method)) {
          window.__calls.writes.push(method);
        }
        return original(method, ...args);
      };
    });

    assert.equal(await page.locator('#dlFailureBtn').count(), 1);
    await page.evaluate(() => {
      switchPage('dlmanager');
      document.querySelector('#dlHistoryTab').click();
    });
    await page.locator('#dlFailureBtn').click();
    await page.locator('.df-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.report === 1);
    await page.waitForFunction(() => document.querySelector('.df-dialog').innerText.includes('old.ckpt'));
    const text = await page.locator('.df-dialog').innerText();
    assert(/失败\s*2/.test(text) && /网络中断或超时\s*1/.test(text) && /无权限或被拒绝\s*1/.test(text));
    assert(text.includes('model.safetensors') && text.includes('连接被掐断'));
    assert(text.includes('检查代理与网络后重试') && text.includes('可以稍后重试'));
    assert(text.includes('不建议直接重试'));
    assert(text.includes('不会自动重试'));
    ok('失败诊断从历史入口打开，展示汇总、原因与建议');

    await page.locator('[data-df-act="refresh"]').click();
    await page.waitForFunction(() => window.__calls.report === 2);
    ok('刷新只重发只读诊断请求');

    await page.evaluate(() => { window.__mode = 'empty'; });
    await page.locator('[data-df-act="refresh"]').click();
    await page.waitForFunction(() => window.__calls.report === 3);
    await page.waitForFunction(() => document.querySelector('.df-dialog').innerText.includes('没有失败记录'));
    ok('没有失败记录时显示空态');

    await page.evaluate(() => { window.__mode = 'error'; });
    await page.locator('[data-df-act="refresh"]').click();
    await page.waitForFunction(() => window.__calls.report === 4);
    await page.waitForFunction(() => document.querySelector('.df-dialog').innerText.includes('下载历史保存损坏'));
    ok('诊断失败时显示错误信息');

    assert.equal(await page.evaluate(() => window.__calls.writes.length), 0);
    ok('失败诊断不调用任何写操作');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.df-dialog').waitFor({ state: 'detached' });
    ok('失败诊断浮层可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' download failure UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
