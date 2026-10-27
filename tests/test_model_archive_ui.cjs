/* 模型归档计划：默认不勾选、取消零调用、确认后只提交勾选项、AI 可关闭；假桥零移动。 */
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
      window.__planCalls = [];
      window.__applyCalls = [];
      window.__confirm = false;
      window.confirmBox = async () => window.__confirm;
      window.mmScan = () => {};
      window.__archiveFixture = {
        ok: true, explicit: true, reliable: true, notes: [], warnings: [],
        archive: { dir: 'D:/archive', valid: true, reason: '' },
        items: [
          { path: 'C:/models/a.safetensors', name: 'a.safetensors', type: 'Checkpoint',
            target: 'D:/archive/models/checkpoints/a.safetensors', size: 100,
            bundle_bytes: 120, sha_state: 'known',
            sidecars: [{ suffix: '.info.json' }, { suffix: '.images' }] },
          { path: 'C:/models/b.safetensors', name: 'b.safetensors', type: 'Lora',
            target: 'D:/archive/models/loras/b.safetensors', size: 50,
            bundle_bytes: 50, sha_state: 'unknown', sidecars: [] },
        ],
        rejected: [{ path: 'C:/models/c.txt', reason: '不是模型权重文件' }],
        totals: { count: 2, bytes: 150, bundle_bytes: 170, sidecars: 2 },
      };
      window.__defaultFixture = {
        ok: true, explicit: false, reliable: false,
        notes: ['引用覆盖不完整，未自动列出未使用模型；请勾选后手动归档。'],
        warnings: [], archive: { dir: 'D:/archive', valid: true, reason: '' },
        items: [], rejected: [], totals: { count: 0, bytes: 0, bundle_bytes: 0, sidecars: 0 },
      };
      api.call = async (method, ...args) => {
        if (method === 'model_archive_plan') {
          window.__planCalls.push(args);
          const explicit = Array.isArray(args[0]) && args[0].length > 0;
          return JSON.stringify(explicit ? window.__archiveFixture : window.__defaultFixture);
        }
        if (method === 'model_archive_apply') {
          window.__applyCalls.push({ paths: args[0], confirm: args[1] });
          return JSON.stringify({
            ok: true, count: args[0].length, archived: args[0],
            msg: '已归档 ' + args[0].length + ' 个模型（可随时恢复）',
            state: { archive: { dir: 'D:/archive', valid: true, reason: '' },
                     archive_dir: 'D:/archive', items: [],
                     totals: { count: 0, bytes: 0, restorable: 0 }, warnings: [] },
          });
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => CftModelArchive.openPlan(['C:/models/a.safetensors']));
    await page.locator('.arc-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.arc-dialog').innerText.includes('a.safetensors'));
    assert.deepEqual(await page.evaluate(() => window.__planCalls[0]),
      [['C:/models/a.safetensors']]);
    const text = await page.locator('.arc-dialog').innerText();
    assert(text.includes('D:/archive') && text.includes('SHA256 已知') && text.includes('SHA256 unknown'));
    assert(text.includes('未列入') && text.includes('不是模型权重文件'));
    assert(text.includes('已选 0 个'));
    assert(await page.locator('[data-act="apply"]').isDisabled());
    assert.equal(await page.locator('[data-arc-pick="C:/models/a.safetensors"]').isChecked(), false);
    ok('归档计划默认不勾选并展示侧车/哈希/拒绝项');

    await page.locator('[data-arc-pick="C:/models/a.safetensors"]').check();
    assert((await page.locator('.arc-dialog').innerText()).includes('已选 1 个'));
    assert(await page.locator('[data-act="apply"]').isEnabled());
    ok('勾选后归档按钮可用');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-act="apply"]').click();
    await page.waitForTimeout(150);
    assert.equal(await page.evaluate(() => window.__applyCalls.length), 0);
    assert.equal(await page.locator('.arc-dialog').count(), 1);
    ok('取消确认时零归档调用');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-act="apply"]').click();
    await page.waitForFunction(() => window.__applyCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__applyCalls[0]),
      { paths: ['C:/models/a.safetensors'], confirm: true });
    await page.waitForFunction(() => document.querySelector('.arc-dialog').innerText.includes('已归档 1 个模型'));
    ok('确认后只提交勾选模型并显示结果');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.arc-dialog').waitFor({ state: 'detached' });
    ok('归档计划可被 AI 安全关闭');

    await page.evaluate(() => CftModelArchive.openPlan([]));
    await page.waitForFunction(() => window.__planCalls.length === 2);
    await page.waitForFunction(() => document.querySelector('.arc-dialog').innerText.includes('未自动列出未使用模型'));
    const auto = await page.locator('.arc-dialog').innerText();
    assert(auto.includes('未引用结论不完整') && auto.includes('没有可归档的模型'));
    assert.deepEqual(await page.evaluate(() => window.__planCalls[1]), [[]]);
    ok('默认计划在覆盖不完整时不列候选');
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' model archive UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
