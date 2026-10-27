/* 手动合集浮层：新建/重命名/删除确认、加入已选、查看筛选、取消零写入与 AI 关闭。 */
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
      window.__collections = [
        { id: 1, name: '夜景', count: 3, created_at: 1700000000, updated_at: 1700000200 },
        { id: 2, name: '角色', count: 0, created_at: 1700000000, updated_at: 1700000100 },
      ];
      window.__calls = { list: 0, saves: [], adds: [], removes: [], deletes: [], writes: [] };
      window.__confirm = true;
      window.__applied = null;
      window.cftCollectionsState = () => ({ selected: [7, 8], activeIds: [], activeLabel: '' });
      window.libApplyCollection = (ids, label) => { window.__applied = { ids, label }; };
      window.libCollectionsChanged = () => {};
      window.confirmBox = async () => window.__confirm;
      api.call = async (method, ...args) => {
        if (method === 'lib_collections') {
          window.__calls.list++;
          return JSON.stringify({ ok: true, items: window.__collections, truncated: false, warnings: [] });
        }
        if (method === 'lib_collection_save') {
          window.__calls.saves.push(args);
          const name = String(args[0] || '');
          const editing = Number(args[1] || 0);
          if (editing) {
            const item = window.__collections.find((x) => x.id === editing);
            if (item) item.name = name;
            return JSON.stringify({ ok: true, id: editing, name, msg: '已重命名合集' });
          }
          const id = Math.max(...window.__collections.map((x) => x.id), 0) + 1;
          window.__collections.push({ id, name, count: 0, created_at: 1700000000, updated_at: 1700000000 });
          return JSON.stringify({ ok: true, id, name, msg: '已新建合集' });
        }
        if (method === 'lib_collection_add') {
          window.__calls.adds.push(args);
          if (!args[2]) return JSON.stringify({ ok: true, need_confirm: true, msg: '将加入 2 项' });
          return JSON.stringify({ ok: true, added: 2, msg: '已加入 2 项' });
        }
        if (method === 'lib_collection_remove') {
          window.__calls.removes.push(args);
          if (!args[2]) return JSON.stringify({ ok: true, need_confirm: true, msg: '将移出 2 项' });
          return JSON.stringify({ ok: true, removed: 2, msg: '已移出 2 项' });
        }
        if (method === 'lib_collection_delete') {
          window.__calls.deletes.push(args);
          if (!args[1]) return JSON.stringify({ ok: true, need_confirm: true, msg: '将删除合集' });
          window.__collections = window.__collections.filter((x) => x.id !== Number(args[0]));
          return JSON.stringify({ ok: true, items_removed: 0, msg: '合集已删除' });
        }
        if (/^(lib_delete|lib_tag_save|lib_missing|model_archive|dl_action)/.test(method)) {
          window.__calls.writes.push(method);
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => switchPage('library'));
    await page.locator('#libCollectionsBtn').click();
    await page.locator('.cl-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.list === 1);
    let text = await page.locator('.cl-dialog').innerText();
    assert(text.includes('夜景') && text.includes('角色'));
    assert(/夜景[\s\S]*3 项/.test(text));
    assert(text.includes('已选条目') && text.includes('2'));
    ok('合集浮层展示名称、计数与已选条目');

    await page.locator('#clName').fill('新合集');
    await page.locator('#clSave').click();
    await page.waitForFunction(() => window.__calls.saves.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.saves[0]), ['新合集', 0]);
    await page.waitForFunction(() => document.querySelector('.cl-dialog').innerText.includes('新合集'));
    ok('新建合集先确认再写入');

    await page.locator('[data-cl-act="edit"][data-id="1"]').click();
    await page.locator('#clName').fill('夜景 2');
    await page.locator('#clSave').click();
    await page.waitForFunction(() => window.__calls.saves.length === 2);
    assert.deepEqual(await page.evaluate(() => window.__calls.saves[1]), ['夜景 2', 1]);
    ok('重命名走同一保存入口并带原合集 id');

    await page.locator('[data-cl-act="add"][data-id="2"]').click();
    await page.waitForFunction(() => window.__calls.adds.length === 2);
    const adds = await page.evaluate(() => window.__calls.adds);
    assert.equal(adds[0][0], 2);
    assert.deepEqual(JSON.parse(adds[0][1]), [7, 8]);
    assert.equal(adds[0][2], false);
    assert.equal(adds[1][2], true);
    ok('加入已选先预览再确认，提交全部已选 id');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-cl-act="delete"][data-id="2"]').click();
    await page.waitForFunction(() => window.__calls.deletes.length === 1);
    assert.equal(await page.evaluate(() => window.__calls.deletes[0][1]), false);
    assert((await page.locator('.cl-dialog').innerText()).includes('角色'));
    ok('删除确认取消时只发预览，不删除');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-cl-act="delete"][data-id="2"]').click();
    await page.waitForFunction(() => window.__calls.deletes.length >= 3);
    await page.waitForFunction(() => !document.querySelector('.cl-dialog').innerText.includes('角色'));
    ok('确认后删除合集并刷新列表');

    await page.locator('[data-cl-act="apply"][data-id="1"]').click();
    await page.waitForFunction(() => window.__applied != null);
    await page.locator('.cl-dialog').waitFor({ state: 'detached' });
    assert.deepEqual(await page.evaluate(() => window.__applied), { ids: [1], label: '夜景 2' });
    ok('查看把合集筛选应用到资源库并关闭浮层');

    await page.evaluate(() => {
      lib.filters.collection_ids = [9];
      lib.collectionLabel = '测试合集';
      libUpdateStats();
    });
    assert((await page.locator('#libCollectionClear').innerText()).includes('测试合集'));
    await page.locator('#libCollectionClear').click();
    assert.deepEqual(await page.evaluate(() => window.__applied), { ids: [], label: '' });
    ok('筛选栏合集徽章可一键清除');

    await page.locator('#libCollectionsBtn').click();
    await page.locator('.cl-dialog').waitFor();
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.cl-dialog').waitFor({ state: 'detached' });
    ok('合集浮层可被 AI 安全关闭');
    assert.equal(await page.evaluate(() => window.__calls.writes.length), 0);
    ok('合集浮层不调用其它写操作');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' collections UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
