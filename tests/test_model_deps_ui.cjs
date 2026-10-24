/* 模型依赖面板的真实浏览器回归：假桥、无网络、无真实下载。 */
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
      window.__depDownloads = [];
      window.__depSearches = [];
      window.__depReports = 0;
      const candidates = (query) => ({
        ok: true, query, total: 1,
        items: [{
          id: 1, name: 'Watercolor Style', type: 'LORA', nsfw: false,
          creator: 'fixture', base_models: ['SDXL'], stats: { downloads: 1200, thumbs_up: 8 },
          versions: [{
            id: 2, name: 'v1.0', base_model: 'SDXL', published_at: '2026-01-01T00:00:00Z',
            file_count: 2,
            files: [
              { id: 3, name: 'watercolor_style.safetensors', size_kb: 1024, type: 'Model', primary: true, sha256: 'AB' },
              { id: 4, name: 'watercolor_style_fp16.safetensors', size_kb: 512, type: 'Model', primary: false, sha256: 'CD' },
            ],
          }],
        }],
      });
      const resolve = (refs) => {
        const items = (refs || []).map((raw) => {
          const name = typeof raw === 'string' ? raw : (raw.name || raw.ref || '');
          if (name === 'watercolor_style.safetensors') return { ref: name, name, local: false, match: 'candidate', search_query: 'watercolor style' };
          if (name === 'exact_one.safetensors') return { ref: name, name, local: false, match: 'exact', model_id: 7, version_id: 99, search_query: 'exact one' };
          if (name === 'local.safetensors') return { ref: name, name, local: true, path: 'D:/models/local.safetensors', sha256: 'ABABABABABABABAB', match: 'local' };
          if (name === 'same.safetensors') return { ref: name, name, local: false, ambiguous: true, match: 'ambiguous', paths: ['D:/one/same.safetensors', 'D:/two/same.safetensors'], search_query: 'same' };
          return { ref: name, name, local: false, match: 'candidate', search_query: name.replace(/\.[^.]+$/, '').replace(/_/g, ' ') };
        });
        return { ok: true, count: items.length, items, library_ready: true, indexed: 3 };
      };
      const report = () => ({
        ok: true, scanned_items: 12, total_items: 12, truncated: false, refs_truncated: false,
        library_ready: true, indexed: 3,
        refs: [
          { ref: 'missing.safetensors', name: 'missing.safetensors', local: false, match: 'candidate',
            search_query: 'missing', count: 2,
            items: [{ id: 1, filename: 'one.png', path: 'D:/out/one.png' },
                    { id: 2, filename: 'two.png', path: 'D:/out/two.png' }] },
          { ref: 'local.safetensors', name: 'local.safetensors', local: true,
            path: 'D:/models/local.safetensors', match: 'local', count: 1,
            items: [{ id: 3, filename: 'three.png', path: 'D:/out/three.png' }] },
        ],
      });
      window.__depReportFixture = report();
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'resolve_model_dependencies') return JSON.stringify(resolve(args[0]));
        if (method === 'search_model_candidates') {
          window.__depSearches.push(args);
          return JSON.stringify(candidates(args[0]));
        }
        if (method === 'download_model_dependencies') {
          window.__depDownloads.push(args[0]);
          const items = (args[0] || []).map((it) => ({
            model_id: it.model_id, version_id: it.version_id,
            file_id: (it.file_ids || [])[0], ok: true, task_id: 'task-' + window.__depDownloads.length,
            dest_dir: 'D:/models/loras/watercolor', msg: '已加入队列',
          }));
          return JSON.stringify({ ok: true, items, task_ids: items.map((i) => i.task_id) });
        }
        if (method === 'library_dependency_report') {
          window.__depReports++;
          return JSON.stringify(report());
        }
        return original(method, ...args);
      };
    });

    // 1) 工作流缺口：候选搜索 → 自动匹配文件 → 显式下载
    await page.evaluate(() => CftModelDeps.openSearch({
      name: 'watercolor_style.safetensors', query: 'watercolor_style', title: '补齐缺失模型',
    }));
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.dep-cand'));
    assert((await page.locator('.dep-dialog').innerText()).includes('补齐缺失模型'));
    assert.equal(await page.locator('.dep-query').inputValue(), 'watercolor style');
    assert.equal(await page.locator('.dep-file').inputValue(), '3');   // 与引用同名，优先选中
    await page.locator('.dep-download').click();
    await page.waitForFunction(() => window.__depDownloads.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__depDownloads[0]),
      [{ model_id: 1, version_id: 2, file_ids: [3] }]);
    assert((await page.locator('.dep-status').last().innerText()).includes('已提交'));
    ok('工作流缺失：搜索候选、同名文件优先、显式 file_id 下载');

    // 2) AI 安全关闭：关闭 = 收起，不确认下载
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.dep-dialog').waitFor({ state: 'detached' });
    assert.equal(await page.evaluate(() => window.__depDownloads.length), 1);
    ok('依赖面板登记为可安全关闭，关闭不触发下载');

    // 3) 精确 ID：可直接补齐，不搜索
    await page.evaluate(() => CftModelDeps.open({
      refs: [{ name: 'exact_one.safetensors', modelVersionId: 99 }], title: '示例图依赖',
    }));
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.dep-badge.exact'));
    await page.locator('.dep-exact').click();
    await page.waitForFunction(() => window.__depDownloads.length === 2);
    assert.deepEqual(await page.evaluate(() => window.__depDownloads[1]),
      [{ model_id: 7, version_id: 99 }]);
    assert.equal(await page.evaluate(() => window.__depSearches.length), 1);  // 没有多搜一次
    await page.evaluate(() => CftModelDeps.close());
    ok('精确 modelVersionId 直接补齐，不搜索、不猜文件');

    // 4) 同名多份：列出全部路径，不替用户选
    await page.evaluate(() => CftModelDeps.open({
      refs: [{ name: 'same.safetensors' }], title: '本地多份',
    }));
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.dep-badge.warn'));
    assert.equal(await page.locator('.dep-open-model').count(), 2);
    assert((await page.locator('.dep-dialog').innerText()).includes('未替你选择'));
    await page.evaluate(() => CftModelDeps.close());
    ok('本地同名多份不自动选边，两个路径都可打开');

    // 5) 全库总览：缺失在前、本地在后、样本计数、刷新
    await page.evaluate(() => CftModelDeps.openReport(window.__depReportFixture));
    await page.locator('.dep-dialog').waitFor();
    assert((await page.locator('.dep-dialog').innerText()).includes('缺失 1'));
    assert((await page.locator('.dep-dialog').innerText()).includes('本地 1'));
    assert((await page.locator('.dep-dialog').innerText()).includes('涉及 2 个资源'));
    assert.equal(await page.locator('.dep-card').count(), 2);
    assert.equal(await page.locator('.dep-card').first().innerText().then((t) => t.includes('missing.safetensors')), true);
    await page.locator('.dep-refresh').click();
    await page.waitForFunction(() => window.__depReports === 1);
    await page.evaluate(() => CftModelDeps.close());
    ok('依赖总览按缺失聚合、保留样本、刷新重新读取索引');

    // 6) 资源库工具栏入口
    await page.evaluate(() => document.querySelector('#libDepsBtn').click());
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => window.__depReports === 2);
    await page.evaluate(() => CftModelDeps.close());
    ok('资源库「依赖缺失」按钮打开总览');

    // 7) 资源库详情动作
    await page.evaluate(() => {
      lib.detail = { path: 'D:/out/x.png', checkpoint: 'local.safetensors',
                     loras: ['watercolor_style.safetensors'], models: [] };
      libDetailAction('deps');
    });
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => document.querySelectorAll('.dep-card').length === 2);
    assert((await page.locator('.dep-dialog').innerText()).includes('本地已有'));
    assert((await page.locator('.dep-dialog').innerText()).includes('需要确认'));
    await page.evaluate(() => CftModelDeps.close());
    ok('资源库详情把 checkpoint + LoRA 一起交给依赖面板');

    // 8) 模型示例图右键入口
    await page.evaluate(() => {
      detailRow = { path: 'D:/models/a.safetensors',
        covers: [{ resources: [{ name: 'exact_one.safetensors', modelVersionId: 99 }] }] };
      detailImgIdx = 0;
      const img = document.createElement('div');
      img.className = 'detail-main-img'; img.id = 'fixtureDetailImg';
      img.style.cssText = 'position:fixed;left:420px;top:220px;width:120px;height:120px;z-index:2';
      document.body.appendChild(img);
      img.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, clientX: 450, clientY: 250 }));
    });
    assert.equal(await page.locator('#ctxMenu [data-act="img_deps"]').count(), 1);
    await page.locator('#ctxMenu [data-act="img_deps"]').click();
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.dep-badge.exact'));
    await page.evaluate(() => { CftModelDeps.close(); document.getElementById('fixtureDetailImg')?.remove(); });
    ok('示例图右键能打开同一依赖面板');

    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' model dependency UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
