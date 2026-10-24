/* 依赖配方：假桥真实 Chromium，验证导出、保存、导入与交接，不联网不下载。 */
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
const recipe = {
  schema_version: 1, kind: 'workflow', title: 'landscape 配方',
  source: { file: 'landscape.png' },
  models: [{ name: 'watercolor.safetensors', type: 'LORA', base_model: 'SDXL', model_id: '1', version_id: '2' }],
  nodes: [{ class_type: 'KSampler' }], notes: [],
};
const exportFixture = {
  ok: true, recipe,
  json: JSON.stringify(recipe, null, 2),
  markdown: '# landscape 配方\n\n| 名称 |\n| --- |\n| watercolor.safetensors |\n',
  json_filename: 'cft-recipe-landscape.json',
  md_filename: 'cft-recipe-landscape.md',
  filename: 'cft-recipe-landscape.json',
  warnings: ['有 1 条模型名称缺失'],
};
const importRecipe = {
  ...recipe, kind: 'refs', title: '分享配方', nodes: [],
  models: [{ name: 'missing.safetensors', model_id: '1', version_id: '2' }],
};
const importFixture = {
  ok: true, recipe: importRecipe,
  refs: [{ name: 'missing.safetensors', modelVersionId: '2' }],
  warnings: ['忽略无效模型条目'],
  json: JSON.stringify(importRecipe, null, 2),
  markdown: '# 分享配方\n',
};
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
      window.__calls = [];
      api.call = async (method, ...args) => {
        window.__calls.push({ method, args });
        if (method === 'workflow_model_matches') return JSON.stringify([]);
        if (method === 'export_workflow_recipe') return JSON.stringify(window.__exportFixture);
        if (method === 'export_dependency_recipe') return JSON.stringify(window.__exportFixture);
        if (method === 'save_recipe_file') return { ok: true, msg: '配方已保存' };
        if (method === 'import_dependency_recipe') return JSON.stringify(window.__importFixture);
        if (method === 'resolve_model_dependencies') {
          return JSON.stringify({
            ok: true,
            items: (args[0] || []).map((r) => ({
              ref: r.name || r.ref, name: r.name || r.ref, local: false,
              match: 'exact', model_id: r.modelId || '', version_id: r.modelVersionId || '',
              search_query: r.name || r.ref,
            })),
          });
        }
        if (method === 'download_model_dependencies') { window.__downloaded = true; return JSON.stringify({ ok: true, items: [] }); }
        return original(method, ...args);
      };
      window.__exportFixture = null;
      window.__importFixture = null;
      window.__downloaded = false;
    });
    await page.evaluate((fixture) => {
      window.__exportFixture = fixture;
      switchPage('workflow');
      return wfRenderResult({ ok: true, file: 'landscape.png', source_path: 'D:/out/landscape.png', node_count: 1, nodes: [{ type: 'KSampler' }], models: ['watercolor.safetensors'] });
    }, exportFixture);
    await page.locator('#wfRecipe').click();
    await page.locator('.recipe-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.recipe-dialog').innerText.includes('watercolor.safetensors'));
    let text = await page.locator('.recipe-dialog').innerText();
    assert(text.includes('KSampler') && text.includes('有 1 条模型名称缺失'));
    ok('工作流导出面板显示模型、节点与提示');
    await page.locator('[data-view="md"]').click();
    assert((await page.locator('.insp-pre').innerText()).includes('# landscape 配方'));
    await page.locator('[data-act="save-md"]').click();
    await page.waitForFunction(() => window.__calls.some((c) => c.method === 'save_recipe_file' && c.args[2] === 'md'));
    const saved = await page.evaluate(() => window.__calls.filter((c) => c.method === 'save_recipe_file').at(-1));
    assert.equal(saved.args[1], 'cft-recipe-landscape.md');
    assert((await page.locator('.recipe-dialog').innerText()).includes('配方已保存'));
    ok('Markdown 预览与保存走系统保存接口，不联网');
    await page.evaluate(() => CftRecipe.close());
    await page.locator('.recipe-dialog').waitFor({ state: 'detached' });

    await page.evaluate((fixture) => {
      window.__importFixture = fixture;
      switchPage('library');
      document.querySelector('#libRecipeBtn').click();
    }, importFixture);
    await page.locator('.recipe-dialog').waitFor();
    await page.locator('.insp-import-text').fill(JSON.stringify({ schema_version: 1, models: [{ name: 'missing.safetensors' }] }));
    await page.locator('[data-act="parse"]').click();
    await page.waitForFunction(() => document.querySelector('.recipe-dialog').innerText.includes('分享配方'));
    text = await page.locator('.recipe-dialog').innerText();
    assert(text.includes('missing.safetensors') && text.includes('忽略无效模型条目'));
    assert(!(text.includes('下载') && text.includes('已开始')));
    await page.locator('[data-act="to-deps"]').click();
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.some((c) => c.method === 'resolve_model_dependencies'));
    assert.equal(await page.locator('.recipe-dialog').count(), 0);
    assert.equal(await page.evaluate(() => window.__downloaded), false);
    ok('导入只解析并交给依赖面板，不自动下载');
    await page.evaluate(() => CftModelDeps.close());
    await page.locator('.dep-dialog').waitFor({ state: 'detached' });

    await page.evaluate(() => {
      switchPage('library');
      document.querySelector('#libRecipeBtn').click();
    });
    await page.locator('.recipe-dialog').waitFor();
    await page.locator('.insp-file-input').setInputFiles({
      name: 'shared.md', mimeType: 'text/markdown',
      buffer: Buffer.from('# 分享配方\n```json\n{"schema_version":1,"models":[{"name":"from-file.safetensors"}]}\n```\n'),
    });
    await page.waitForFunction(() => document.querySelector('.recipe-dialog').innerText.includes('已读取：shared.md'));
    assert((await page.locator('.recipe-dialog').innerText()).includes('分享配方'));
    ok('配方文件选择走 FileReader，显示文件名与解析结果');
    await page.evaluate(() => CftRecipe.close());
    await page.locator('.recipe-dialog').waitFor({ state: 'detached' });

    await page.evaluate(() => {
      switchPage('library');
      CftModelDeps.open({ refs: [{ name: 'missing.safetensors', modelVersionId: '2' }], title: '资源依赖' });
    });
    await page.locator('.dep-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.dep-dialog').innerText.includes('missing.safetensors'));
    await page.locator('.dep-recipe').click();
    await page.locator('.recipe-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.some((c) => c.method === 'export_dependency_recipe' && c.args[1] === '模型依赖配方'));
    const depExport = await page.evaluate(() => window.__calls.filter((c) => c.method === 'export_dependency_recipe').at(-1));
    assert.equal(depExport.args[3], 'refs');
    ok('依赖面板可导出当前引用配方');
    await page.evaluate(() => { CftRecipe.close(); CftModelDeps.close(); });
    await page.locator('.recipe-dialog').waitFor({ state: 'detached' });
    await page.locator('.dep-dialog').waitFor({ state: 'detached' });

    await page.evaluate(() => {
      lib.detail = {
        filename: 'shot.png', checkpoint: 'base.safetensors',
        loras: ['lora.safetensors'], models: [], path: 'D:/out/shot.png',
      };
      libDetailAction('recipe');
    });
    await page.locator('.recipe-dialog').waitFor();
    await page.waitForFunction(() => window.__calls.filter((c) => c.method === 'export_dependency_recipe' && c.args[3] === 'media').length === 1);
    const detailExport = await page.evaluate(() => window.__calls.filter((c) => c.method === 'export_dependency_recipe' && c.args[3] === 'media').at(-1));
    assert.deepEqual(detailExport.args[0], ['base.safetensors', 'lora.safetensors']);
    assert.equal(detailExport.args[2].file, 'shot.png');
    ok('资源库详情可导出资源配方，来源只留文件名');
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.recipe-dialog').waitFor({ state: 'detached' });
    ok('配方面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' recipe UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
