/* 标签治理面板：只读报告、合并/清理二次确认、取消零调用与 AI 关闭。 */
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
      window.__calls = { health: 0, merge: [], cleanup: [], preview: [], save: [], remove: [] };
      window.__confirm = false;
      window.confirmBox = async () => window.__confirm;
      window.__health = {
        ok: true,
        groups: [{
          parent_id: null, name: '夜景', suggested: 1, affected: 1,
          tags: [
            { id: 1, name: ' 夜景 ', color: '', parent_id: null, count: 2, visible_count: 2, children: 0 },
            { id: 2, name: '夜景', color: '', parent_id: null, count: 1, visible_count: 1, children: 0 },
          ],
        }],
        unused: [
          { id: 3, name: '未用', color: '', parent_id: null, count: 0, visible_count: 0, children: 0 },
          { id: 4, name: '父级', color: '', parent_id: null, count: 0, visible_count: 0, children: 1 },
        ],
        broken: [{ id: 9, name: '孤儿', parent_id: 99 }],
        cycles: [], truncated: { groups: false, unused: false, tags: false },
        tags: [
          { id: 1, name: ' 夜景 ', color: '#223344', parent_id: null, count: 2, visible_count: 2, children: 0 },
          { id: 2, name: '夜景', color: '', parent_id: null, count: 1, visible_count: 1, children: 0 },
          { id: 3, name: '未用', color: '', parent_id: null, count: 0, visible_count: 0, children: 0 },
          { id: 4, name: '父级', color: '', parent_id: null, count: 0, visible_count: 0, children: 1 },
          { id: 6, name: '子级', color: '', parent_id: 4, count: 1, visible_count: 1, children: 0 },
        ],
        totals: { tags: 5, duplicate_groups: 1, duplicate_tags: 2, unused: 2,
                  unused_cleanable: 1, broken_parents: 1, cycles: 0, orphan_links: 0 },
        warnings: ['测试夹具：父级缺失'],
      };
      api.call = async (method, ...args) => {
        if (method === 'lib_tag_health') {
          window.__calls.health++;
          return JSON.stringify(window.__health);
        }
        if (method === 'lib_tag_merge') {
          window.__calls.merge.push({ from: args[0], to: args[1], confirm: args[2] });
          return JSON.stringify({ ok: true, merged: 1, affected: 1, msg: '已合并' });
        }
        if (method === 'lib_tag_cleanup') {
          window.__calls.cleanup.push({ ids: args[0], confirm: args[1] });
          return JSON.stringify({ ok: true, purged: args[0].length, msg: '已删除 1 个未使用标签' });
        }
        if (method === 'lib_tag_edit_preview') {
          window.__calls.preview.push({ id: args[0], name: args[1], color: args[2], parent: args[3] });
          return JSON.stringify({
            ok: true, tag: { id: 6, name: '子级', color: '', parent_id: 4 },
            name: args[1], color: args[2], parent_id: args[3] > 0 ? args[3] : null,
            changes: { name: args[1] !== '子级', color: false, parent: false }, changed: true,
            usage: 1, visible_count: 1, children: 0, would_merge: false, merge_target: null,
            links_moved: 0, deduped: 0, children_moved: 0, cycle_reset: false,
            duplicate_hints: [], warnings: [],
          });
        }
        if (method === 'lib_tag_save') {
          window.__calls.save.push({ id: args[0], name: args[1], color: args[2], parent: args[3] });
          return JSON.stringify({ ok: true, id: args[0], msg: '' });
        }
        if (method === 'lib_tag_delete') {
          window.__calls.remove.push(args[0]);
          return JSON.stringify({ ok: true, removed: 1 });
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.CftTagHealth.open());
    await page.locator('.tagd-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.health === 1);
    await page.waitForFunction(() => document.querySelector('.tagd-dialog').innerText.includes('夜景'));
    const text = await page.locator('.tagd-dialog').innerText();
    assert(text.includes('重复组') && text.includes('可清理'));
    assert(text.includes('仍有 1 个子标签') && text.includes('父级缺失 1 个'));
    assert(await page.locator('[data-tag-act="cleanup"]').isDisabled());
    assert(await page.locator('[data-tag-unused="4"]').isDisabled());
    ok('治理面板只读加载并展示重复组、未使用与层级告警');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-tag-act="merge"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__calls.merge.length), 0);
    ok('取消合并确认时零调用');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-tag-act="merge"]').click();
    await page.waitForFunction(() => window.__calls.merge.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.merge[0]),
      { from: 2, to: 1, confirm: true });
    await page.waitForFunction(() => document.querySelector('.tagd-dialog').innerText.includes('已合并 1 个标签到'));
    await page.waitForFunction(() => window.__calls.health === 2);
    ok('确认后只把非目标标签并入所选目标');

    await page.locator('[data-tag-unused="3"]').check();
    assert(await page.locator('[data-tag-act="cleanup"]').isEnabled());
    assert((await page.locator('.tagd-dialog').innerText()).includes('清理选中（1）'));
    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-tag-act="cleanup"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__calls.cleanup.length), 0);
    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-tag-act="cleanup"]').click();
    await page.waitForFunction(() => window.__calls.cleanup.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.cleanup[0]),
      { ids: ['3'], confirm: true });
    await page.waitForFunction(() => document.querySelector('.tagd-dialog').innerText.includes('已删除 1 个未使用标签'));
    ok('清理未使用标签取消零调用、确认后只提交勾选 id');

    await page.locator('[data-tag-tab="tree"]').click();
    await page.waitForFunction(() => document.querySelector('.tagd-dialog').innerText.includes('标签树'));
    assert(await page.locator('[data-tag-row="6"]').count() === 1);
    const padding = await page.locator('[data-tag-row="6"]').evaluate((el) => el.style.paddingLeft);
    assert.equal(padding, '26px');
    ok('标签树按父子层级渲染');

    await page.locator('[data-tag-act="edit"][data-id="6"]').click();
    assert(await page.locator('[data-tag-act="save"]').isDisabled());
    const parentOptions = await page.locator('[data-tag-field="parent"] option').allTextContents();
    assert(!parentOptions.includes('子级'));
    await page.locator('[data-tag-field="name"]').fill('子级 2');
    await page.locator('[data-tag-act="preview"]').click();
    await page.waitForFunction(() => window.__calls.preview.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.preview[0]),
      { id: 6, name: '子级 2', color: '', parent: 4 });
    assert((await page.locator('.tagd-dialog').innerText()).includes('名称 子级 → 子级 2'));
    assert(!(await page.locator('[data-tag-act="save"]').isDisabled()));
    ok('编辑表单排除自身、预览影响后才允许保存');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-tag-act="save"]').click();
    await page.waitForTimeout(150);
    assert.equal(await page.evaluate(() => window.__calls.save.length), 0);
    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-tag-act="save"]').click();
    await page.waitForFunction(() => window.__calls.save.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__calls.save[0]),
      { id: 6, name: '子级 2', color: '', parent: 4 });
    await page.waitForFunction(() => document.querySelector('.tagd-dialog').innerText.includes('已保存标签'));
    ok('保存标签取消零调用、确认后提交预览值并刷新');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-tag-act="delete"][data-id="4"]').click();
    await page.waitForTimeout(150);
    assert.equal(await page.evaluate(() => window.__calls.remove.length), 0);
    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-tag-act="delete"][data-id="4"]').click();
    await page.waitForFunction(() => window.__calls.remove.length === 1);
    assert.equal(await page.evaluate(() => window.__calls.remove[0]), 4);
    await page.waitForFunction(() => document.querySelector('.tagd-dialog').innerText.includes('已删除标签「父级」'));
    ok('删除标签二次确认，取消零调用、确认后只删目标');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.tagd-dialog').waitFor({ state: 'detached' });
    ok('标签治理面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' tag health UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
