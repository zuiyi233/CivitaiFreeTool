/* 模型使用画像：假桥真实 Chromium，验证总览、样本、二次确认删除与模型详情内联。 */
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
const coverage = {
  models: 3, media_ready: true, media_scanned: 1, media_total: 1,
  media_truncated: false, media_no_meta: 0, workflows_scanned: 1,
  workflow_sources: ['D:/wf'], workflow_history: 1, workflows_truncated: false,
  unused_reliable: true, scanned_at: 1700000000, notes: ['示例覆盖提示'],
};
const unused = {
  path: 'D:/models/unused.safetensors', name: 'unused.safetensors', type: 'LORA', base: 'SDXL',
  size: 1048576, mtime: 1, usage_count: 0, media_count: 0, workflow_count: 0, last_used: 0,
  model_id: '3', version_id: '33', version_ids: ['33'], duplicate_group: '', path_issue: '',
  has_sidecar: false, media_samples: [], workflow_samples: [],
};
const base = {
  ...unused, path: 'D:/models/base.safetensors', name: 'base.safetensors', usage_count: 2,
  media_count: 1, workflow_count: 1, last_used: 1800, model_id: '1', version_id: '11',
  version_ids: ['11'], has_sidecar: true,
};
const reportFixture = {
  ok: true, coverage, items: [base, unused], unused: [unused],
  multi_version: [{ model_id: '1', name: 'base', versions: ['11', '12'], count: 2, size: 2097152,
    paths: ['D:/models/base.safetensors', 'D:/models/base_v2.safetensors'] }],
  path_issues: [{ ...unused, path: 'D:/models/gone.safetensors', name: 'gone.safetensors', path_issue: 'missing' }],
  missing_sidecar: [unused],
};
const profileFixture = {
  ok: true, item: base,
  media: [{ filename: 'a.png', path: 'D:/out/a.png', mtime: 1700, ambiguous: false, kind: 'media' }],
  workflows: [{ title: 'wf.json', path: 'D:/wf/wf.json', mtime: 1800, ambiguous: false, kind: 'workflow' }],
  coverage,
};
(async () => {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.addInitScript(init);
    await page.goto('http://127.0.0.1:' + server.address().port);
    await page.waitForFunction(() => window.__ready);
    await page.evaluate(() => {
      const original = api.call.bind(api);
      window.__rm = [];
      window.__folders = [];
      api.call = async (method, ...args) => {
        if (method === 'model_usage_report') return JSON.stringify(window.__report);
        if (method === 'model_usage_profile') return JSON.stringify(window.__profile);
        if (method === 'rm_file') { window.__rm.push(args[0]); return { ok: true, msg: '已移入回收站' }; }
        if (method === 'open_in_folder') { window.__folders.push(args[0]); return { ok: true }; }
        if (method === 'get_model_detail') return JSON.stringify({
          ok: true, path: args[0], name: 'base.safetensors',
          info: { name: 'base.safetensors', type: 'Checkpoint', baseModel: 'SDXL',
            version: { name: 'v1' }, creator: {}, trainedWords: [], description: '' },
          covers: [],
        });
        return original(method, ...args);
      };
      window.__report = null;
      window.__profile = null;
      switchPage('library');
    });
    await page.evaluate((r) => { window.__report = r; }, reportFixture);
    await page.locator('#libUsageBtn').click();
    await page.locator('.usage-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.usage-dialog').innerText.includes('unused.safetensors'));
    let text = await page.locator('.usage-dialog').innerText();
    assert(text.includes('覆盖范围') && text.includes('未引用结论完整') && text.includes('模型 3'));
    assert(text.includes('未引用 1') && text.includes('多版本 1') && text.includes('路径异常 1'));
    ok('使用总览显示覆盖范围与四类计数');
    await page.evaluate((p) => { window.__profile = p; }, profileFixture);
    await page.locator('[data-act="profile"]').first().click();
    await page.waitForFunction(() => document.querySelector('.usage-dialog').innerText.includes('资源库引用'));
    text = await page.locator('.usage-dialog').innerText();
    assert(text.includes('a.png') && text.includes('wf.json') && text.includes('资源库 1'));
    ok('单模型画像显示资源库与工作流样本');
    await page.locator('[data-act="report"]').click();
    await page.waitForFunction(() => document.querySelector('.usage-dialog').innerText.includes('覆盖范围'));
    await page.locator('[data-tab="multi_version"]').click();
    assert((await page.locator('.usage-dialog').innerText()).includes('11 / 12'));
    ok('多版本分组显示版本列表，不删除文件');
    await page.locator('[data-tab="unused"]').click();
    const del = page.locator('.usage-dialog [data-act="delete"]').first();
    await del.click();
    assert((await page.locator('.usage-dialog [data-act="delete"]').first().innerText()).includes('确认'));
    assert.equal(await page.evaluate(() => window.__rm.length), 0);
    await page.locator('.usage-dialog [data-act="delete"]').first().click();
    await page.waitForFunction(() => window.__rm.length === 1);
    assert.equal(await page.evaluate(() => window.__rm[0]), 'D:/models/unused.safetensors');
    assert(!(await page.locator('.usage-dialog').innerText()).includes('unused.safetensors'));
    ok('未引用清理必须二次点击，第一次不删除');
    await page.evaluate(() => CftUsage.close());
    await page.locator('.usage-dialog').waitFor({ state: 'detached' });

    await page.evaluate(async (p) => {
      window.__profile = p;
      switchPage('models');
      await showModelDetail('D:/models/base.safetensors');
    }, profileFixture);
    await page.waitForFunction(() => document.querySelector('#dUsageBody').innerText.includes('资源库 1'));
    const inline = await page.locator('#dUsageBody').innerText();
    assert(inline.includes('工作流 1') && inline.includes('a.png') && inline.includes('wf.json'));
    await page.locator('#dUsageOpen').click();
    await page.locator('.usage-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.usage-dialog').innerText.includes('资源库引用'));
    ok('模型详情内联使用情况可打开完整样本');
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.usage-dialog').waitFor({ state: 'detached' });

    await page.evaluate((r) => {
      window.__report = { ...r, coverage: { ...r.coverage, unused_reliable: false, notes: ['资源库未扫描，结论不完整'] } };
      CftUsage.openReport();
    }, reportFixture);
    await page.waitForFunction(() => document.querySelector('.usage-dialog').innerText.includes('覆盖范围不完整'));
    assert.equal(await page.locator('.usage-dialog [data-act="delete"]').count(), 0);
    assert((await page.locator('.usage-dialog').innerText()).includes('不会提供删除'));
    ok('覆盖不完整时不提供删除按钮');
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.usage-dialog').waitFor({ state: 'detached' });
    ok('使用画像面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' usage UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
