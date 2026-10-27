/* 全局检索命令面板：Ctrl+K、分组、键盘/点击跳转、空状态与 AI 安全关闭。 */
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
function ok(s) { console.log('OK ' + s); passed++; }

function fixture(query) {
  if (query === "none") {
    return { ok: true, query, groups: [], total: 0, truncated: false, warnings: [] };
  }
  if (query === "warn") {
    return {
      ok: true, query, groups: [{ kind: "models", total: 1, items: [
        { id: "D:/models/warn.safetensors", title: "warn.safetensors", subtitle: "LORA",
          path: "D:/models/warn.safetensors", match: "name", action: "model" }] }],
      total: 1, truncated: false, warnings: ["资源库还没有索引；扫描一次资源库后即可参与检索"],
    };
  }
  return {
    ok: true, query: "alpha",
    groups: [
      { kind: "models", total: 1, items: [
        { id: "D:/models/alpha.safetensors", title: "alpha.safetensors",
          subtitle: "LORA · SDXL · v2", path: "D:/models/alpha.safetensors",
          match: "name", action: "model" }] },
      { kind: "media", total: 1, items: [
        { id: 7, title: "alpha_render.png", subtitle: "图片 .png · alpha.safetensors",
          path: "D:/out/alpha_render.png", match: "name", action: "media" }] },
      { kind: "workflows", total: 1, items: [
        { id: "D:/wf/alpha.json", title: "alpha.json", subtitle: "工作流目录 · 12 个节点",
          path: "D:/wf/alpha.json", match: "name", action: "workflow" }] },
      { kind: "downloads", total: 2, items: [
        { id: "t1", title: "alpha_task.safetensors", subtitle: "队列 · 下载中 · Alpha",
          path: "D:/models", dest_dir: "D:/models", scope: "task", status: "downloading",
          match: "name", action: "download" },
        { id: "h1", title: "alpha_old.safetensors", subtitle: "历史 · 已完成 · Alpha",
          path: "D:/models/alpha_old.safetensors", dest_dir: "D:/models", scope: "history",
          status: "done", match: "name", action: "download" }] },
      { kind: "tags", total: 1, items: [
        { id: 1, title: "#alpha", subtitle: "3 项资源", path: "", match: "tag", action: "tag" }] },
    ],
    total: 6, truncated: false, warnings: [],
  };
}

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

    const fixtures = { alpha: fixture('alpha'), none: fixture('none'), warn: fixture('warn') };
    await page.evaluate((payload) => {
      window.__gsFixtures = payload;
      window.__searchCalls = [];
      window.__pages = [];
      window.__modelDetail = [];
      window.__libDetail = [];
      window.__wfAnalyze = [];
      window.__libLoads = [];
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'global_search') {
          window.__searchCalls.push(args);
          const key = String(args[0]);
          const data = window.__gsFixtures[key] || window.__gsFixtures.none;
          return JSON.stringify(Object.assign({}, data, { query: key }));
        }
        return original(method, ...args);
      };
      window.switchPage = (name) => { window.__pages.push(name); };
      window.showModelDetail = async (p) => { window.__modelDetail.push(p); };
      window.libShowDetail = async (id) => { window.__libDetail.push(id); };
      window.wfAnalyze = async (p) => { window.__wfAnalyze.push(p); };
      window.libLoad = async (reset) => { window.__libLoads.push(reset); };
      window.refreshDownloadHistory = async () => { };
      window.renderDownloadHistory = () => { };
    }, fixtures);

    await page.keyboard.press('Control+K');
    await page.locator('.gs-mask').waitFor();
    assert.equal(await page.locator('.gs-input').evaluate((el) => el === document.activeElement), true);
    assert((await page.locator('.gs-body').innerText()).includes('跨库搜索'));
    ok('Ctrl+K 打开命令面板并聚焦输入框');

    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => window.__searchCalls.length === 1);
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    assert.deepEqual(await page.evaluate(() => window.__searchCalls[0]), ['alpha', null, 20]);
    const bodyText = await page.locator('.gs-body').innerText();
    for (const label of ['模型', '资源', '工作流', '下载', '标签']) assert(bodyText.includes(label));
    assert.equal(await page.locator('.gs-item').count(), 6);
    assert((await page.locator('.gs-summary').innerText()).includes('共 6 条'));
    ok('输入后跨五类分组展示，调用参数为 (query, null, 20)');

    await page.keyboard.press('Escape');
    await page.locator('.gs-mask').waitFor({ state: 'detached' });
    await page.locator('#globalSearchBtn').click();
    await page.locator('.gs-mask').waitFor();
    ok('Esc 关闭后搜索按钮可重新打开');

    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    await page.keyboard.press('ArrowDown');
    const selected = await page.locator('.gs-item.is-sel').innerText();
    assert(selected.includes('alpha_render.png'));
    await page.keyboard.press('Enter');
    await page.locator('.gs-mask').waitFor({ state: 'detached' });
    await page.waitForFunction(() => window.__libDetail.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__pages.slice(-1)), ['library']);
    assert.deepEqual(await page.evaluate(() => window.__libDetail), [7]);
    ok('键盘 ↓ + Enter 打开资源详情并跳到资源库页');

    await page.keyboard.press('Control+K');
    await page.locator('.gs-mask').waitFor();
    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    await page.locator('.gs-item').filter({ hasText: 'alpha.safetensors' }).first().click();
    await page.waitForFunction(() => window.__modelDetail.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__modelDetail), ['D:/models/alpha.safetensors']);
    assert.deepEqual(await page.evaluate(() => window.__pages.slice(-1)), ['models']);
    ok('点击模型结果打开模型详情');

    await page.keyboard.press('Control+K');
    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    await page.locator('.gs-item').filter({ hasText: 'alpha.json' }).click();
    await page.waitForFunction(() => window.__wfAnalyze.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__wfAnalyze), ['D:/wf/alpha.json']);
    assert.deepEqual(await page.evaluate(() => window.__pages.slice(-1)), ['workflow']);
    ok('点击工作流结果进入现有分析流程');

    await page.evaluate(() => {
      const row = document.createElement('tr');
      row.dataset.taskId = 't1';
      document.querySelector('#dlTable tbody').appendChild(row);
    });
    await page.keyboard.press('Control+K');
    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    await page.locator('.gs-item').filter({ hasText: 'alpha_task.safetensors' }).click();
    await page.waitForFunction(() => document.querySelector('#dlTable tbody tr[data-task-id="t1"]')
      .classList.contains('gs-hit'));
    assert.deepEqual(await page.evaluate(() => window.__pages.slice(-1)), ['dlmanager']);
    ok('点击队列结果切到任务列表并高亮对应行');

    await page.evaluate(() => {
      const row = document.createElement('tr');
      row.dataset.historyId = 'h1';
      document.querySelector('#dlHistoryTable tbody').appendChild(row);
    });
    await page.keyboard.press('Control+K');
    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    await page.locator('.gs-item').filter({ hasText: 'alpha_old.safetensors' }).click();
    await page.waitForFunction(() => document.querySelector('#dlHistoryTable tbody tr[data-history-id="h1"]')
      .classList.contains('gs-hit'));
    assert.equal(await page.locator('#dlHistoryPanel').evaluate((el) => el.hidden), false);
    assert.equal(await page.locator('#dlHistorySearch').inputValue(), 'alpha_old.safetensors');
    ok('点击历史结果切到历史页签、带入搜索词并高亮对应行');

    await page.keyboard.press('Control+K');
    await page.locator('.gs-input').fill('alpha');
    await page.waitForFunction(() => document.querySelectorAll('.gs-item').length === 6);
    await page.locator('.gs-item').filter({ hasText: '#alpha' }).click();
    await page.waitForFunction(() => window.__libLoads.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__pages.slice(-1)), ['library']);
    assert.deepEqual(await page.evaluate(() => window.__libLoads), [true]);
    assert.equal(await page.locator('#libTagF').inputValue(), '1');
    assert((await page.locator('#libTagF option:checked').innerText()).includes('alpha'));
    ok('点击标签结果切到资源库并按该标签过滤');

    await page.keyboard.press('Control+K');
    await page.locator('.gs-input').fill('none');
    await page.waitForFunction(() => window.__searchCalls.some((args) => args[0] === 'none'));
    await page.waitForFunction(() => document.querySelector('.gs-body .gs-state'));
    assert((await page.locator('.gs-body').innerText()).includes('没有匹配结果'));
    ok('空结果显示明确文案');

    await page.locator('.gs-input').fill('warn');
    await page.waitForFunction(() => window.__searchCalls.some((args) => args[0] === 'warn'));
    await page.waitForSelector('.gs-warn');
    assert((await page.locator('.gs-warn').innerText()).includes('资源库还没有索引'));
    assert.equal(await page.locator('.gs-item').count(), 1);
    ok('后端警告在结果上方如实展示');

    const actionsBefore = await page.evaluate(() =>
      window.__modelDetail.length + window.__libDetail.length + window.__wfAnalyze.length +
      window.__libLoads.length);
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.gs-mask').waitFor({ state: 'detached' });
    const actionsAfter = await page.evaluate(() =>
      window.__modelDetail.length + window.__libDetail.length + window.__wfAnalyze.length +
      window.__libLoads.length);
    assert.equal(actionsAfter, actionsBefore);
    ok('AI 关闭命令面板只收起，不触发任何跳转');

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' global search UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
