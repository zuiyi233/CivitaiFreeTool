/* 智能相册：下拉套用筛选、保存当前筛选二次确认、取消零调用、删除确认。 */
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
      window.__calls = { list: [], save: [], remove: [] };
      window.__albums = [
        { name: '夜景', count: 12, filters: {
          kind: 'image', q: '夜', checkpoints: ['ckpt'], tag_ids: [5],
          samplers: ['euler'], sizes: ['512x768'], starred: true, duration_min: 1 } },
        { name: '视频', count: 3, filters: { kind: 'video' } },
      ];
      api.call = async (method, ...args) => {
        if (method === 'lib_smart_albums') {
          return JSON.stringify({ ok: true, albums: window.__albums, total: window.__albums.length,
                                  truncated: false, warnings: [], corrupt: false });
        }
        if (method === 'lib_rescan_if_stale') return JSON.stringify({ started: false });
        if (method === 'lib_scan_state') return JSON.stringify({ running: false, msg: '', total: 0, roots: [] });
        if (method === 'lib_list') {
          window.__calls.list.push(JSON.parse(args[0] || '{}'));
          return JSON.stringify({ ok: true, items: [], total: 0, limit: 200, facets: {
            checkpoints: [{ name: 'ckpt', count: 1 }], loras: [], dirs: [],
            tags: [{ id: 5, name: '夜景', count: 1 }],
            samplers: [{ name: 'euler', count: 1 }], schedulers: [],
            sizes: [{ name: '512x768', count: 1 }] } });
        }
        if (method === 'lib_smart_album_save') {
          const call = { name: args[0], filters: JSON.parse(args[1] || '{}'), confirm: !!args[2] };
          window.__calls.save.push(call);
          return JSON.stringify(call.confirm
            ? { ok: true, saved: true, msg: '已新建相册「' + call.name + '」' }
            : { ok: true, action: 'create', warnings: ['测试提示：只保存筛选'], album: call });
        }
        if (method === 'lib_smart_album_delete') {
          window.__calls.remove.push({ name: args[0], confirm: !!args[1] });
          return JSON.stringify({ ok: true, deleted: 1, msg: '已删除相册「' + args[0] + '」' });
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => switchPage('library'));
    await page.waitForFunction(() => document.querySelectorAll('#libAlbumSel option').length === 3);
    const options = await page.locator('#libAlbumSel option').allTextContents();
    assert(options[0].includes('智能相册（2）'));
    assert(options.includes('夜景（12）') && options.includes('视频（3）'));
    ok('相册下拉加载并显示命中数量');

    const before = await page.evaluate(() => window.__calls.list.length);
    await page.selectOption('#libAlbumSel', '夜景');
    await page.click('#libAlbumApply');
    await page.waitForFunction((n) => window.__calls.list.length > n, before);
    const last = await page.evaluate(() => window.__calls.list.at(-1));
    assert.equal(last.kind, 'image');
    assert.equal(last.q, '夜');
    assert.deepEqual(last.checkpoints, ['ckpt']);
    assert.deepEqual(last.tag_ids, [5]);
    assert.deepEqual(last.samplers, ['euler']);
    assert.deepEqual(last.sizes, ['512x768']);
    assert.equal(last.starred, true);
    assert.equal(last.duration_min, 1);
    const status = await page.locator('#statusBar, #status').first().innerText().catch(() => '');
    assert(await page.evaluate(() => (document.body.innerText || '').includes('已套用相册「夜景」')));
    ok('套用相册把全部筛选条件恢复到查询（含标签/采样器/尺寸/收藏/时长）');

    await page.click('#libAlbumSave');
    await page.waitForSelector('#libAlbumName');
    await page.fill('#libAlbumName', '测试相册');
    await page.locator('.rename-dialog:has(#libAlbumName) #cfOk').click();
    await page.waitForFunction(() => window.__calls.save.length === 1);
    const preview = await page.evaluate(() => window.__calls.save[0]);
    assert.equal(preview.name, '测试相册');
    assert.equal(preview.confirm, false);
    assert.equal(preview.filters.kind, 'image');
    assert.deepEqual(preview.filters.tag_ids, [5]);
    assert.equal(preview.filters.q, '夜');
    await page.waitForFunction(() => document.body.innerText.includes('新建相册「测试相册」'));
    await page.locator('.rename-dialog:has-text("新建相册「测试相册」") #cfOk').click();
    await page.waitForFunction(() => window.__calls.save.length === 2);
    const saved = await page.evaluate(() => window.__calls.save[1]);
    assert.equal(saved.confirm, true);
    assert.deepEqual(saved.filters, preview.filters);
    await page.waitForFunction(() => document.body.innerText.includes('已新建相册「测试相册」'));
    ok('保存当前筛选：先预览、确认后才写入，筛选条件原样提交');

    await page.click('#libAlbumSave');
    await page.waitForSelector('#libAlbumName');
    await page.fill('#libAlbumName', '取消测试');
    await page.locator('.rename-dialog:has(#libAlbumName) #cfOk').click();
    await page.waitForFunction(() => window.__calls.save.length === 3);
    await page.locator('.rename-dialog:has-text("新建相册「取消测试」") #cfCancel').click();
    await page.waitForTimeout(150);
    assert.equal(await page.evaluate(() => window.__calls.save.length), 3);
    ok('保存确认框取消时零写入');

    await page.selectOption('#libAlbumSel', '视频');
    await page.click('#libAlbumDel');
    await page.waitForFunction(() => document.body.innerText.includes('删除相册「视频」'));
    await page.locator('.rename-dialog:has-text("删除相册「视频」") #cfCancel').click();
    await page.waitForTimeout(150);
    assert.equal(await page.evaluate(() => window.__calls.remove.length), 0);
    await page.click('#libAlbumDel');
    await page.waitForFunction(() => document.body.innerText.includes('删除相册「视频」'));
    await page.locator('.rename-dialog:has-text("删除相册「视频」") #cfOk').click();
    await page.waitForFunction(() => window.__calls.remove.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.remove[0]),
      { name: '视频', confirm: true });
    await page.waitForFunction(() => document.body.innerText.includes('已删除相册「视频」'));
    ok('删除相册取消零调用、确认后只提交相册名');

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' smart album UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
