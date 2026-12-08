/* 更新影响/更新记录：假桥真实 Chromium；影响只读，回滚必须二次点击。 */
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
const modelPath = 'D:/models/base.safetensors';
const rec = {
  model_id: '1', model_name: 'Alpha', model_type: 'LORA', local_version: '10',
  local_name: 'v1', local_base: 'SDXL', has_update: true, latest_version: '20',
  latest_name: 'v2', latest_base: 'Illustrious', latest_size: 2097152,
  url: 'https://civitai.red/models/1?modelVersionId=20',
  ver_list: [
    { id: '20', name: 'v2', base: 'Illustrious', size: 2097152, url: 'https://civitai.red/models/1?modelVersionId=20' },
    { id: '21', name: 'v3', base: 'Illustrious', size: 3145728, url: 'https://civitai.red/models/1?modelVersionId=21' },
  ],
};
const impactFixture = {
  ok: true,
  summary: { count: 1, referenced: 1, with_warnings: 1, total_new_bytes: 2097152, truncated: false },
  coverage: { media_ready: true, workflows_scanned: 1 },
  warnings: ['base.safetensors：底模会从 SDXL 换成 Illustrious：依赖它的工作流/资源库条目可能需要重新验证'],
  items: [{
    path: modelPath, name: 'base.safetensors', model_id: '1', model_name: 'Alpha', type: 'LORA',
    base: 'SDXL', local_version: '10', local_name: 'v1', new_version: '20', new_name: 'v2',
    new_base: 'Illustrious', new_url: 'https://civitai.red/models/1?modelVersionId=20',
    new_bytes: 2097152, target_dir: 'D:/models', dir_exists: true, dir_writable: true,
    free_bytes: 10000000000,
    usage: { media_count: 2, workflow_count: 1, usage_count: 3, last_used: 1800, duplicate_group: '' },
    samples: { media: [{ filename: 'a.png', path: 'D:/out/a.png' }], workflow: [{ title: 'wf.json', path: 'D:/wf/wf.json' }] },
    warnings: ['底模会从 SDXL 换成 Illustrious：依赖它的工作流/资源库条目可能需要重新验证'],
  }],
};
const journalFixture = {
  ok: true, count: 2,
  items: [
    { id: 'e1', model_name: 'Alpha', old_path: 'D:/models/base.safetensors',
      new_path: 'D:/models/base_v2.safetensors', old_name: 'v1', new_name: 'v2',
      old_version: '10', new_version: '20', old_exists: true, new_exists: true,
      status: 'done', created_at: 1700000000, note: '', rollback: null },
    { id: 'e2', model_name: 'Beta', old_path: 'D:/models/beta.safetensors',
      new_path: '', old_name: 'v1', new_name: 'v2', old_version: '10', new_version: '20',
      old_exists: false, new_exists: false, status: 'failed', created_at: 1699990000,
      note: '下载中断', rollback: { status: 'redownload_queued', msg: '旧版已加入下载队列；新版文件保持不动' } },
  ],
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
    await page.evaluate(({ modelPath, rec, impact, journal }) => {
      const original = api.call.bind(api);
      window.__impactCalls = [];
      window.__rollbacks = [];
      window.__opened = [];
      api.call = async (method, ...args) => {
        if (method === 'update_impact') { window.__impactCalls.push(args); return JSON.stringify(impact); }
        if (method === 'update_journal') return JSON.stringify(journal);
        if (method === 'rollback_update') { window.__rollbacks.push(args); return { ok: true, mode: 'trash_new', msg: '新版已移入回收站，旧版未改动' }; }
        if (method === 'open_in_folder' || method === 'open_url') { window.__opened.push(args[0]); return { ok: true }; }
        if (method === 'model_usage_profile') return JSON.stringify({ ok: true, item: {}, media: [], workflows: [], coverage: {} });
        if (method === 'get_model_updates') return JSON.stringify({ ok: true, items: {} });
        return original(method, ...args);
      };
      // 更新页行：只关心「影响」入口与批量确认，不触发真实检查
      state.mmUpdItems = { [modelPath]: rec };
      state.models = [];
      state.updSel = new Set([modelPath]);
      switchPage('updates');
      renderUpdatesPage();
    }, { modelPath, rec, impact: impactFixture, journal: journalFixture });
    await page.waitForFunction(() => document.querySelectorAll('#updTbody .upd-impact').length === 1);

    await page.locator('#updTbody .upd-impact').click();
    await page.locator('.upd-safety-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.upd-safety-dialog').innerText.includes('影响摘要'));
    let text = await page.locator('.upd-safety-dialog').innerText();
    assert(text.includes('Alpha') && text.includes('有引用 1') && text.includes('被引用 3 处') &&
      text.includes('需注意 1'), text);
    assert(text.includes('底模会从 SDXL 换成 Illustrious') && text.includes('资源库：a.png'));
    assert(text.includes('新版体积') && text.includes('剩余空间'));
    const impactArgs = await page.evaluate(() => window.__impactCalls);
    assert.deepEqual(impactArgs[0], [[modelPath], '20']);
    ok('更新行「影响」显示引用、兼容性、空间与样本，且只发只读请求');

    await page.locator('.upd-safety-dialog [data-act="close"]').click();
    await page.locator('.upd-safety-dialog').waitFor({ state: 'detached' });
    await page.locator('#updJournal').click();
    await page.locator('.upd-safety-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.upd-safety-dialog').innerText.includes('更新记录'));
    text = await page.locator('.upd-safety-dialog').innerText();
    assert(text.includes('旧版在') && text.includes('新版在') && text.includes('旧版不在'));
    assert(text.includes('旧版重新下载中') && text.includes('下载中断'));
    const rb = page.locator('.upd-safety-dialog [data-act="rollback"]');
    assert.equal(await rb.count(), 1, '只有可回滚的条目显示回滚按钮');
    await rb.click();
    assert((await rb.innerText()).includes('确认'));
    assert.equal(await page.evaluate(() => window.__rollbacks.length), 0);
    assert((await page.locator('.upd-safety-dialog').innerText()).includes('再次点击'));
    await page.locator('.upd-safety-dialog [data-act="rollback"]').click();
    await page.waitForFunction(() => window.__rollbacks.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__rollbacks[0]), ['e1', true]);
    ok('更新记录区分旧版/新版存在状态，回滚必须二次点击后才带 confirm=true');

    await page.evaluate(() => CftUpdateSafety.close());
    await page.locator('.upd-safety-dialog').waitFor({ state: 'detached' });
    assert.equal(await page.locator('#updDlSel').isEnabled(), true, '已有选中项时批量更新可用');
    await page.locator('#updDlSel').click();
    await page.waitForFunction(() => {
      const d = [...document.querySelectorAll('.rename-dialog')].find((x) => x.innerText.includes('确认批量更新'));
      return !!d;
    });
    const confirmText = await page.evaluate(() => {
      const d = [...document.querySelectorAll('.rename-dialog')].find((x) => x.innerText.includes('确认批量更新'));
      return d ? d.innerText : '';
    });
    assert(confirmText.includes('影响摘要') && confirmText.includes('1 个存在引用') && confirmText.includes('兼容/空间提示'));
    await page.locator('#cfCancel').click();
    assert.equal(await page.evaluate(() => window.__rollbacks.length), 1, '取消批量更新不得入队或回滚');
    ok('批量更新确认框先显示影响摘要，取消后没有任何动作');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' update safety UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
