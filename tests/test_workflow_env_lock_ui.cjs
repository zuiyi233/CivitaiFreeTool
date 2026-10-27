/* 工作流环境锁：导出复制/保存、导入差异预览、无差异提示、AI 关闭；假桥零写盘。 */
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
      window.__exportCalls = [];
      window.__diffCalls = [];
      window.__saveCalls = [];
      window.__copied = '';
      window.__copyText = async (text) => { window.__copied = String(text || ''); return true; };
      window.__lock = {
        format: 'cft-env-lock', version: 1, created_at: 1793006400,
        workflow: { name: 'anima.json', node_count: 4, models: 2 },
        comfyui: { reachable: true, mode: 'object_info' },
        packs: [
          { title: 'Anima Pack', repo: 'https://github.com/example/anima',
            version: '1.2', commit: 'abc1234def', installed: true, disabled: false,
            requirements: ['torch>=2.0'], requirements_status: 'declared',
            nodes: ['AnimaLoader'] },
        ],
        models: [
          { name: 'a.safetensors', type: 'Checkpoint', base: 'SDXL', match: 'local' },
          { name: 'b.safetensors', type: 'Lora', base: '', match: 'exact' },
        ],
        classes: [
          { class_type: 'KSampler', status: 'available' },
          { class_type: 'GoneNode', status: 'missing' },
        ],
        truncated: { packs: false, models: false, classes: false },
        notes: [],
      };
      window.__diffFull = {
        ok: true, workflow: { name: 'anima.json' }, created_at: 1793006400,
        comfyui: { reachable: false, mode: 'manager-map' },
        summary: {
          packs: { same: 1, changed: 0, missing: 1, disabled: 0 },
          models: { local: 0, duplicate: 0, exact: 1, candidate: 0 },
          classes: { available: 1, missing: 1, unknown: 1, frontend: 0 },
          differences: 3,
        },
        packs: [{ title: 'Missing Pack', repo: 'https://github.com/example/missing',
                  state: 'missing', installed: false, problems: [],
                  version: { lock: '1.0', local: '' }, commit: { lock: 'abc', local: '' },
                  requirements: { lock: 1, local: 0 }, nodes: ['GoneNode'] }],
        models: [{ name: 'b.safetensors', type: 'Checkpoint', base: '', state: 'exact',
                   lock_match: 'exact', model_id: '9', version_id: '9',
                   local_count: 0 }],
        classes: [{ class_type: 'GoneNode', state: 'missing' },
                  { class_type: 'KSampler', state: 'unknown' }],
        suggestions: ['缺少节点包：Missing Pack（https://github.com/example/missing）',
                      '缺少模型：b.safetensors（可按版本精确补齐）'],
        notes: ['ComfyUI 未连接：节点是否可用只能标 unknown，不能据此认定缺失。'],
        warnings: [],
      };
      window.__diffEmpty = Object.assign({}, window.__diffFull, {
        summary: { packs: { same: 2, changed: 0, missing: 0, disabled: 0 },
                   models: { local: 2, duplicate: 0, exact: 0, candidate: 0 },
                   classes: { available: 2, missing: 0, unknown: 0, frontend: 0 },
                   differences: 0 },
        packs: [], models: [], classes: [], suggestions: [], notes: [],
      });
      window.__useEmpty = false;
      api.call = async (method, ...args) => {
        if (method === 'workflow_environment_lock') {
          window.__exportCalls.push(args[0]);
          return JSON.stringify({ ok: true, lock: window.__lock });
        }
        if (method === 'workflow_environment_diff') {
          window.__diffCalls.push(args[0]);
          return JSON.stringify(window.__useEmpty ? window.__diffEmpty : window.__diffFull);
        }
        if (method === 'save_recipe_file') {
          window.__saveCalls.push({ content: args[0], filename: args[1], fmt: args[2] });
          return JSON.stringify({ ok: true, path: 'D:/exports/anima-env-lock.json',
                                  msg: '配方已保存' });
        }
        return original(method, ...args);
      };
    });

    await page.evaluate(() => CftEnvLock.openExport({ path: 'C:/wf/anima.json', title: 'anima.json' }));
    await page.locator('.env-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.env-dialog').innerText.includes('Anima Pack'));
    assert.deepEqual(await page.evaluate(() => window.__exportCalls), ['C:/wf/anima.json']);
    const exportText = await page.locator('.env-dialog').innerText();
    assert(exportText.includes('工作流 anima.json') && exportText.includes('ComfyUI 已连接'));
    assert(exportText.includes('abc1234def') && exportText.includes('b.safetensors'));
    ok('环境锁导出显示节点包/模型摘要');

    await page.locator('[data-act="copy"]').click();
    await page.waitForFunction(() => window.__copied.includes('cft-env-lock'));
    assert(await page.evaluate(() => window.__copied.includes('AnimaLoader')));
    ok('环境锁可复制 JSON');

    await page.locator('[data-act="save"]').click();
    await page.waitForFunction(() => window.__saveCalls.length === 1);
    const saved = await page.evaluate(() => window.__saveCalls[0]);
    assert(saved.filename === 'anima.json-env-lock.json' && saved.fmt === 'json');
    assert(saved.content.includes('cft-env-lock'));
    await page.waitForFunction(() => document.querySelector('.env-dialog').innerText.includes('anima-env-lock.json'));
    ok('环境锁可保存到所选位置');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.env-dialog').waitFor({ state: 'detached' });
    ok('环境锁导出可被 AI 安全关闭');

    await page.evaluate(() => CftEnvLock.openImport());
    await page.locator('.env-dialog').waitFor();
    await page.locator('[data-act="diff"]').click();
    await page.waitForFunction(() => document.querySelector('.env-dialog').innerText.includes('请先粘贴'));
    assert.equal(await page.evaluate(() => window.__diffCalls.length), 0);
    ok('空输入不发起差异对比');

    await page.locator('#envLockText').fill('{"format":"cft-env-lock","version":1}');
    await page.locator('[data-act="diff"]').click();
    await page.waitForFunction(() => window.__diffCalls.length === 1);
    assert.equal(await page.evaluate(() => window.__diffCalls[0]), '{"format":"cft-env-lock","version":1}');
    await page.waitForFunction(() => document.querySelector('.env-dialog').innerText.includes('差异 3 项'));
    const diffText = await page.locator('.env-dialog').innerText();
    assert(diffText.includes('本机缺少') && diffText.includes('Missing Pack'));
    assert(diffText.includes('缺少模型：b.safetensors') && diffText.includes('ComfyUI 离线'));
    assert(diffText.includes('GoneNode') && diffText.includes('unknown'));
    ok('导入环境锁按包/模型/节点分组显示差异');

    await page.evaluate(() => { window.__useEmpty = true; });
    await page.locator('[data-act="diff"]').click();
    await page.waitForFunction(() => window.__diffCalls.length === 2);
    await page.waitForFunction(() => document.querySelector('.env-dialog').innerText.includes('没有差异'));
    ok('无差异时明确说明');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.env-dialog').waitFor({ state: 'detached' });
    ok('导入环境锁可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' workflow env lock UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
