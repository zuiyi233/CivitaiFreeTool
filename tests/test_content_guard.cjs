/* 内容脚本自检 guard：弹层能问出页面模块是否生效，页面异常能上报到后台日志。
 *
 * 背景：扩展重载后内容脚本可能被静默杀掉或某个文件解析失败，页面看起来正常，
 * 只有浏览器扩展错误页有线索。guard.js 是最早加载的内容脚本，负责回答 pageHealth
 * 探针并捕获隔离世界里的异常。这里用真浏览器钉住三件事：
 *   1) 重复注入 guard 不报错，pageHealth 只回一次且模块状态如实；
 *   2) 脚本异常被记录并通过 contentError 上报（同一错误节流）；
 *   3) 页面类型（列表/详情/图片）与缺失模块能被弹层识别。
 *
 * 跑法：PLAYWRIGHT_BROWSERS_PATH=... node tests/test_content_guard.cjs
 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwCandidates = [process.env.PLAYWRIGHT_PATH, path.join(root, '.tools', 'node_modules', 'playwright'),
  path.join(root, 'node_modules', 'playwright')].filter(Boolean);
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium = null;
for (const candidate of pwCandidates) {
  try { ({ chromium } = require(candidate)); break; } catch (_) { /* 试下一个 */ }
}
if (!chromium) {
  console.log('SKIP guard：playwright 不可用（试过 ' + pwCandidates.join(' / ') + '）');
  process.exit(0);
}

const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const MOCK = `<!doctype html><html><head><meta charset="utf-8"></head><body><div id="app">probe</div></body></html>`;
let passed = 0;
const ok = (name) => { passed++; console.log('OK ' + name); };

function installMocks() {
  window.__cftSent = [];
  window.__cftListeners = [];
  window.__cftPageErrors = [];
  window.addEventListener('error', (e) => window.__cftPageErrors.push(String(e.message || '')));
  window.chrome = {
    runtime: {
      id: 'test-extension',
      lastError: null,
      getManifest: () => ({ version: '2.8.7' }),
      sendMessage(msg, cb) { window.__cftSent.push(msg); if (cb) setTimeout(() => cb({ ok: true }), 0); },
      onMessage: { addListener(fn) { window.__cftListeners.push(fn); } },
    },
  };
}

const health = (page) => page.evaluate(() => new Promise((resolve) => {
  const msg = { __cft: true, to: 'content', type: 'pageHealth' };
  let out = null;
  const respond = (r) => { out = r; };
  window.__cftListeners.forEach((fn) => fn(msg, {}, respond));
  setTimeout(() => resolve(out), 30);
}));

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultNavigationTimeout(15000);
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.route('**://civitai.com/models*', (r) => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: MOCK }));
    await page.goto('https://civitai.com/models');
    await page.evaluate(installMocks);
    await page.addScriptTag({ content: read('chrome-extension/content/guard.js') });
    await page.addScriptTag({ content: read('chrome-extension/content/guard.js') });
    await page.waitForTimeout(100);
    assert.deepEqual(errors, [], 'guard 重复注入不应报错');
    assert.equal(await page.evaluate(() => window.__cftListeners.length), 1, '重复注入只注册一个监听器');
    const bare = await health(page);
    assert.equal(bare && bare.ok, true, '只有 guard 时也要回答 pageHealth');
    assert.equal(bare.kind, 'list', '页面类型应识别为列表页');
    assert.equal(bare.ready.util, false, '没加载 util 时不能谎报 ready');
    assert.equal(bare.ready.log, false, '没加载 log 时不能谎报 ready');
    ok('guard 幂等：重复注入不报错，缺模块时如实回答 pageHealth');

    for (const rel of ['chrome-extension/lib/util.js', 'chrome-extension/lib/log.js',
      'chrome-extension/lib/model-status.js']) {
      await page.addScriptTag({ content: read(rel) });
    }
    await page.evaluate(() => { window.__cftListStatusReady = true; window.__cftModelPageReady = true; });
    const full = await health(page);
    for (const key of ['util', 'log', 'modelStatus', 'listStatus', 'modelPage']) {
      assert.equal(full.ready[key], true, key + ' 应报告为已加载');
    }
    assert.equal(full.version, '2.8.7', '版本取自 manifest');
    assert.equal(full.path, '/models', '路径随页面');
    ok('模块齐全时 pageHealth 报告对应 ready 与版本');

    await page.evaluate(() => {
      window.__cftSent.length = 0;
      window.dispatchEvent(new ErrorEvent('error', {
        message: 'boom', filename: 'https://civitai.com/content/list-status.js',
        lineno: 12, colno: 3, error: new Error('boom'),
      }));
      window.dispatchEvent(new ErrorEvent('error', {
        message: 'boom', filename: 'https://civitai.com/content/list-status.js',
        lineno: 12, colno: 3, error: new Error('boom'),
      }));
    });
    await page.waitForTimeout(150);
    const sent = await page.evaluate(() => window.__cftSent.filter((m) => m && m.type === 'contentError')
      .map((m) => m.payload));
    assert.equal(sent.length, 1, '同一错误在节流窗口内只上报一次，实际 ' + sent.length);
    assert.equal(sent[0].module, 'list-status.js', '模块名从文件名提取');
    assert.equal(sent[0].kind, 'error', '错误类型');
    assert.ok(String(sent[0].path).startsWith('list:'), '上报带页面类型');
    assert.ok(String(sent[0].stack).includes('boom'), '上报带堆栈');
    const afterErr = await health(page);
    assert.ok(afterErr.errors.length >= 1, 'pageHealth 里能看到最近错误');
    ok('页面异常被节流上报，并在 pageHealth 里可读');

    const img = await browser.newPage();
    const imgErrors = [];
    img.on('pageerror', (e) => imgErrors.push(e.message));
    await img.route('**://civitai.com/images/**', (r) => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: MOCK }));
    await img.goto('https://civitai.com/images/123');
    await img.evaluate(installMocks);
    await img.addScriptTag({ content: read('chrome-extension/content/guard.js') });
    const imageHealth = await health(img);
    assert.equal(imageHealth.kind, 'images', '图片页类型');
    assert.deepEqual(imgErrors, [], '图片页 guard 无报错');
    await img.close();
    ok('图片页类型识别正确');

    const searchPage = await browser.newPage();
    const searchErrors = [];
    searchPage.on('pageerror', (e) => searchErrors.push(e.message));
    await searchPage.route('**://civitai.com/search/models*', (r) => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: MOCK }));
    await searchPage.goto('https://civitai.com/search/models?category=style&modelType=LORA');
    await searchPage.evaluate(installMocks);
    await searchPage.addScriptTag({ content: read('chrome-extension/content/guard.js') });
    const searchHealth = await health(searchPage);
    assert.equal(searchHealth.kind, 'list', '模型搜索页 /search/models 也识别为列表页');
    assert.equal(searchHealth.path, '/search/models', '路径保留 /search/models');
    assert.deepEqual(searchErrors, [], '搜索页 guard 无报错');
    await searchPage.close();
    ok('模型搜索页 /search/models 类型识别为列表页');

    // 个人主页模型列表：/user/<名字>（作者链接落点）与 /user/<名字>/models；/user/account 等保留路径不算
    for (const [profilePath, expectKind] of [['/user/VelvetS', 'list'], ['/user/VelvetS/models', 'list'], ['/user/VelvetS/images', 'other'], ['/user/account', 'other']]) {
      const profPage = await browser.newPage();
      const profErrors = [];
      profPage.on('pageerror', (e) => profErrors.push(e.message));
      await profPage.route('**://civitai.com/user/**', (r) => r.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: MOCK }));
      await profPage.goto('https://civitai.com' + profilePath);
      await profPage.evaluate(installMocks);
      await profPage.addScriptTag({ content: read('chrome-extension/content/guard.js') });
      const profHealth = await health(profPage);
      assert.equal(profHealth.kind, expectKind, profilePath + ' 的页面类型：' + JSON.stringify(profHealth));
      assert.equal(profHealth.path, profilePath, '路径保留 ' + profilePath);
      assert.deepEqual(profErrors, [], profilePath + ' guard 无报错');
      await profPage.close();
    }
    ok('个人主页模型列表 /user/<名字>[/models] 识别为列表页，图片标签页与 /user/account 不误判');

    assert.deepEqual(errors, [], '页面全程无脚本错误');
    console.log('PASSED ' + passed);
  } finally {
    await browser.close();
  }
})().catch((err) => { console.error(err && err.stack || err); process.exit(1); });
