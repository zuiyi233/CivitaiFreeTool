/* 模型列表工作台：今日/待测筛选、徽章快捷面板、多选篮子、站点自检（Playwright fixture）。 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwPath = process.env.PLAYWRIGHT_PATH || path.join(root, '.tools', 'node_modules', 'playwright');
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium;
try { ({ chromium } = require(pwPath)); }
catch (e) { console.log('SKIP 列表工作台：playwright 不可用：' + e.message); process.exit(0); }
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

function cardsHtml() {
  return Array.from({ length: 4 }, (_, i) => {
    const id = i + 1;
    return '<article class="card" data-model="' + id + '" style="height:150px;border:1px solid #ccc">'
      + '<a href="https://civitai.com/models/' + id + '">model ' + id + '</a></article>';
  }).join('');
}

function installChromeMock() {
  const now = Date.now();
  const todaySec = Math.floor(now / 1000) - 30;
  const oldSec = Math.floor(now / 1000) - 5 * 86400;
  const entries = {
    'model:1': {
      key: 'model:1', modelId: '1', versionId: '', state: 'downloaded', matched: 'model', checkedAt: now,
      downloaded_at: todaySec, downloaded_src: 'history',
      local: { model_id: 1, version_id: 101, version_name: 'v1', model_name: 'Alpha 模型', model_type: 'Checkpoint',
        base_model: 'SDXL 1.0', size: 2147483648, exists: true, path: 'L:\\Models\\alpha.safetensors',
        downloaded_at: todaySec, trained_words: ['alpha_style', 'portrait'] },
      trial: { done: false, marked_at: 0, pending: true, recent: true },
    },
    'model:2': {
      key: 'model:2', modelId: '2', versionId: '', state: 'not_downloaded', matched: 'none', checkedAt: now,
    },
    'model:3': {
      key: 'model:3', modelId: '3', versionId: '', state: 'update_available', matched: 'version', checkedAt: now,
      downloaded_at: oldSec, downloaded_src: 'library',
      local: { model_id: 3, version_id: 301, version_name: 'v1', model_name: 'Beta LoRA', model_type: 'LORA',
        base_model: 'SDXL 1.0', size: 188743680, exists: true, path: 'L:\\Models\\beta.safetensors',
        downloaded_at: oldSec, trained_words: ['beta_trigger'] },
      update: { has_update: true, latest_url: 'https://civitai.com/api/download/models/399', latest_name: 'v2' },
      trial: { done: false, marked_at: 0, pending: true, recent: true },
    },
    'model:4': {
      key: 'model:4', modelId: '4', versionId: '', state: 'downloaded', matched: 'model', checkedAt: now,
      downloaded_at: oldSec, downloaded_src: 'history',
      local: { model_id: 4, version_id: 401, version_name: 'v1', model_name: 'Gamma 模型', model_type: 'Checkpoint',
        size: 1073741824, exists: true, path: 'L:\\Models\\gamma.safetensors', downloaded_at: oldSec, trained_words: [] },
      trial: { done: true, marked_at: now - 1000, pending: false, recent: true },
    },
  };
  window.__entries = entries;
  window.__cache = { version: 1, savedAt: now, entries };
  window.__sent = [];
  window.__copied = '';
  window.__listener = null;
  try { Object.defineProperty(navigator, 'clipboard', { value: { writeText(t) { window.__copied = String(t); return Promise.resolve(); } } }); } catch (_) {}
  window.chrome = {
    runtime: {
      lastError: null,
      getManifest() { return { version: '2.10.0' }; },
      sendMessage(msg, cb) {
        window.__sent.push(msg);
        const reply = (v) => { if (typeof cb === 'function') setTimeout(() => cb(v), 0); };
        if (msg && msg.type === 'modelStatusQuery') {
          const byKey = {};
          for (const item of (msg.payload && msg.payload.items) || []) {
            if (window.__entries[item.key]) byKey[item.key] = window.__entries[item.key];
          }
          reply({ ok: true, byKey });
          return;
        }
        if (msg && msg.type === 'modelTrialSet') {
          const p = msg.payload || {};
          const done = p.done !== false;
          const marked = done ? Math.floor(Date.now() / 1000) : 0;
          const changed = {};
          for (const k of Object.keys(window.__entries)) {
            const e = window.__entries[k];
            if (e.local && e.local.path === p.path) {
              e.trial = { done, marked_at: marked, pending: !done, recent: true };
              changed[k] = e;
            }
          }
          window.__cache.entries = window.__entries;
          reply({ ok: true, path: p.path, done, marked_at: marked, entries: changed, touched: Object.keys(changed) });
          return;
        }
        if (msg && msg.type === 'revealPath') { reply({ ok: true }); return; }
        if (msg && msg.type === 'cft-batch-start') { reply({ ok: true, msg: 'ok' }); return; }
        if (msg && msg.type === 'extDiagnostics') {
          reply({ ok: true, version: '2.10.0', cache: { entries: 4, downloaded: 3, today: 1, pending: 2 },
            diag: { lastRefreshAt: Date.now(), lastRefreshOk: true, lastRefreshReason: 'heartbeat', lastRefreshQueried: 1, lastRefreshCount: 2 }, inFlight: false });
          return;
        }
        reply({ ok: true });
      },
      onMessage: { addListener(fn) { window.__listener = fn; } },
    },
    storage: {
      local: {
        get(key, cb) { cb({ cftModelStatusV1: window.__cache }); },
        set(value, cb) { if (typeof cb === 'function') cb(); },
      },
      onChanged: { addListener(fn) { window.__storageListener = fn; } },
    },
  };
}

async function load(page, html, url) {
  await page.route('https://civitai.com/**', (route) => route.fulfill({
    status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + html + '</body>',
  }));
  await page.addInitScript(installChromeMock);
  await page.goto(url || 'https://civitai.com/models');
  await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
  await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
  await page.waitForSelector('#cft-selection-bar', { timeout: 15000 });
}

// 搜索模型页（/search/models）真实卡片结构（2026-12-27 civitai.red 实测）：
// wrapper → 圆角卡片外框（relative）→ [data-card-hover] → 唯一模型链接（带 modelVersionId）；
// 实测 /models 与 /search/models 两类列表卡片当前都没有作者链接（a[href^="/user/"]）、链接也无文本只有 aria-label，
// 徽章走卡片内绝对定位兜底（内联分支保留给真正带可读作者链接的卡片）。
function searchCardsHtml() {
  const card = (id, vid, label) => '<div class="cDkATW_wrapper" id="c' + id + '">'
    + '<div class="frame relative flex overflow-hidden rounded-md" style="position:relative;width:240px;height:150px;border:1px solid #ccc">'
    + '<div data-card-hover="true" class="content" style="height:100%">'
    + '<a aria-label="' + label + '" href="/models/' + id + '/model-' + id + '?modelVersionId=' + vid + '"><span></span></a>'
    + '</div></div></div>';
  return '<div class="grid" style="display:grid;grid-template-columns:repeat(2,240px);gap:12px">'
    + card(11, 1101, 'Search Alpha') + card(12, 1202, 'Search Beta') + card(13, 1303, 'Search Gamma')
    + card(14, 1404, 'Search Delta') + '</div>';
}

const SEARCH_URL = 'https://civitai.com/search/models?category=style&modelType=LORA&sortBy=models_v9%3Ametrics.downloadCount%3Adesc';

// 个人主页模型列表（/user/<名字> 与 /user/<名字>/models）：同一类圆角卡片，链接不带 modelVersionId（按 model: 键查状态）
const PROFILE_URL = 'https://civitai.com/user/VelvetS/models';
function profileCardsHtml() {
  const card = (id, label) => '<div class="cDkATW_wrapper" id="c' + id + '">'
    + '<div class="frame relative flex overflow-hidden rounded-md" style="position:relative;width:240px;height:150px;border:1px solid #ccc">'
    + '<div data-card-hover="true" class="content" style="height:100%">'
    + '<a aria-label="' + label + '" href="/models/' + id + '/model-' + id + '"><span></span></a>'
    + '</div></div></div>';
  return '<div class="grid" style="display:grid;grid-template-columns:repeat(2,240px);gap:12px">'
    + card(21, 'Profile Alpha') + card(22, 'Profile Beta') + '</div>';
}

async function loadProfile(page, html) {
  await page.route('https://civitai.com/**', (route) => route.fulfill({
    status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + html + '</body>',
  }));
  await page.addInitScript(installChromeMock);
  await page.goto(PROFILE_URL);
  await page.evaluate(() => {
    const now = Date.now();
    Object.assign(window.__entries, {
      'model:21': { key: 'model:21', modelId: '21', versionId: '', state: 'downloaded', matched: 'model', checkedAt: now },
      'model:22': { key: 'model:22', modelId: '22', versionId: '', state: 'not_downloaded', matched: 'none', checkedAt: now },
    });
    window.__cache.entries = window.__entries;
  });
  await page.addStyleTag({ content: read('chrome-extension/content/content.css') });
  await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
  await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
  await page.waitForSelector('#cft-selection-bar', { timeout: 15000 });
}

async function loadSearch(page, html) {
  await page.route('https://civitai.com/**', (route) => route.fulfill({
    status: 200, contentType: 'text/html', body: '<!doctype html><body style="margin:0">' + html + '</body>',
  }));
  await page.addInitScript(installChromeMock);
  await page.goto(SEARCH_URL);
  await page.evaluate(() => {
    const now = Date.now();
    Object.assign(window.__entries, {
      'version:1101': { key: 'version:1101', modelId: '11', versionId: '1101', state: 'downloaded', matched: 'version', checkedAt: now,
        local: { model_id: 11, version_id: 1101, version_name: 'v1', model_name: 'Search Alpha', model_type: 'LORA',
          base_model: 'MOSS Image', size: 1048576, exists: true, path: 'L:\\Models\\search-alpha.safetensors',
          downloaded_at: now, trained_words: ['search_alpha'] } },
      'version:1202': { key: 'version:1202', modelId: '12', versionId: '1202', state: 'not_downloaded', matched: 'none', checkedAt: now },
      'version:1303': { key: 'version:1303', modelId: '13', versionId: '1303', state: 'update_available', matched: 'version', checkedAt: now,
        update: { has_update: true, latest_url: 'https://civitai.com/api/download/models/1304', latest_name: 'v2' } },
      // 搜索页按版本键查询：本机装的是同模型另一版本时返回 other_version（确定结论，不是未知）
      'version:1404': { key: 'version:1404', modelId: '14', versionId: '1404', state: 'other_version', matched: 'other_version', checkedAt: now,
        local: { model_id: 14, version_id: 1400, version_name: 'v1', model_name: 'Search Delta', model_type: 'LORA',
          base_model: 'MOSS Image', size: 1048576, exists: true, path: 'L:\\Models\\search-delta.safetensors',
          downloaded_at: now - 86400000, trained_words: [] } },
    });
    window.__cache.entries = window.__entries;
  });
  await page.addStyleTag({ content: read('chrome-extension/content/content.css') });
  await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
  await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
  await page.waitForSelector('#cft-selection-bar', { timeout: 15000 });
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1000, height: 900 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await load(page, cardsHtml());
    await page.waitForFunction(() => document.querySelectorAll('.cft-list-status').length === 4, null, { timeout: 15000 });
    const filterCount = (key) => page.locator('#cft-selection-bar [data-cft-filter="' + key + '"] .cft-filter-count').textContent();
    assert.equal(await filterCount('today'), '1', '今日下载计数');
    assert.equal(await filterCount('trial_pending'), '2', '待测计数');
    assert.equal(await filterCount('downloaded'), '2');
    assert.equal(await filterCount('not_downloaded'), '1');

    const badgeText = (model) => page.evaluate((m) => {
      const b = document.querySelector('article[data-model="' + m + '"] .cft-list-status');
      return b ? b.textContent : '';
    }, model);
    assert.ok((await badgeText(1)).includes('今日') && (await badgeText(1)).includes('待测'), '1 号徽章带今日与待测：' + await badgeText(1));
    assert.ok((await badgeText(4)).includes('已测'), '4 号徽章带已测：' + await badgeText(4));
    assert.ok(!(await badgeText(2)).includes('待测'), '未下载不显示待测');
    assert.equal(await page.locator('#cft-selection-bar [data-cft-basket-send]').isVisible(), false, '未勾选时不显示提交所选');
    assert.equal(await page.locator('#cft-selection-bar [data-cft-health]').isVisible(), false, '健康时不显示适配告警');

    await page.click('#cft-selection-bar [data-cft-filter="today"]');
    await page.waitForFunction(() => document.querySelectorAll('.card:not(.cft-filtered-out)').length === 1);
    assert.equal(await page.locator('.card:not(.cft-filtered-out)').getAttribute('data-model'), '1');
    await page.click('#cft-selection-bar [data-cft-filter="trial_pending"]');
    await page.waitForFunction(() => document.querySelectorAll('.card:not(.cft-filtered-out)').length === 2);
    await page.click('#cft-selection-bar [data-cft-filter="all"]');
    await page.waitForFunction(() => document.querySelectorAll('.card.cft-filtered-out').length === 0);
    console.log('OK 今日下载 / 待测筛选计数与徽章小标签');

    // 快捷面板：打开目录 / 复制触发词 / 标记已测
    await page.click('article[data-model="1"] .cft-list-status');
    await page.waitForSelector('#cft-quick-panel', { timeout: 5000 });
    let panelText = await page.locator('#cft-quick-panel').textContent();
    assert.ok(panelText.includes('Alpha 模型') && panelText.includes('Alpha 模型') && panelText.includes('L:\\Models\\alpha.safetensors'), '面板应显示标题与本地路径：' + panelText);
    assert.ok(panelText.includes('今日下载') && panelText.includes('待测'), '面板应显示今日/待测标记');
    await page.click('#cft-quick-panel button:has-text("打开目录")');
    await page.waitForFunction(() => window.__sent.some((m) => m.type === 'revealPath' && m.payload && m.payload.path === 'L:\\Models\\alpha.safetensors'));
    await page.click('#cft-quick-panel button:has-text("复制触发词")');
    await page.waitForFunction(() => /alpha_style/.test(window.__copied));
    assert.ok((await page.locator('#cft-quick-panel').textContent()).includes('2 个触发词'));
    await page.click('#cft-quick-panel button:has-text("标记已测")');
    await page.waitForFunction(() => window.__sent.some((m) => m.type === 'modelTrialSet' && m.payload && m.payload.done === true));
    await page.waitForFunction(() => {
      const b = document.querySelector('article[data-model="1"] .cft-list-status');
      return b && b.textContent.includes('已测') && !b.textContent.includes('待测');
    }, null, { timeout: 5000 });
    await page.waitForFunction(() => document.querySelector('#cft-quick-panel button') && /改回待测/.test(document.querySelector('#cft-quick-panel').textContent));
    assert.equal(await filterCount('trial_pending'), '1', '标记已测后待测计数减一');
    await page.keyboard.press('Escape');
    await page.waitForFunction(() => !document.getElementById('cft-quick-panel'));

    // 快捷面板：有更新项直接下载新版
    await page.click('article[data-model="3"] .cft-list-status');
    await page.waitForSelector('#cft-quick-panel');
    await page.click('#cft-quick-panel button:has-text("下载新版")');
    await page.waitForFunction(() => window.__sent.some((m) => m.type === 'cft-batch-start' && Array.isArray(m.urls) && m.urls[0] === 'https://civitai.com/api/download/models/399'));
    await page.keyboard.press('Escape');
    console.log('OK 徽章快捷操作面板：打开目录、复制触发词、标记已测、下载新版');

    // 多选篮子 + 确认预检
    await page.click('article[data-model="2"] .cft-pick');
    await page.click('article[data-model="3"] .cft-pick');
    await page.waitForFunction(() => document.querySelector('#cft-selection-bar [data-cft-basket-send]').textContent === '提交所选 (2)');
    assert.equal(await page.locator('.cft-pick.selected').count(), 2);
    assert.equal(await page.evaluate(() => location.pathname), '/models', '点勾选框不能导航');
    await page.click('#cft-selection-bar [data-cft-basket-send]');
    await page.waitForSelector('#cft-basket-confirm');
    const confirmText = await page.locator('#cft-basket-confirm').textContent();
    assert.ok(confirmText.includes('已选 2 个模型') && confirmText.includes('未下载 1') && confirmText.includes('有更新 1'), '预检汇总：' + confirmText);
    assert.ok(confirmText.includes('Beta LoRA'), '预检应列出模型标题：' + confirmText);
    const before = await page.evaluate(() => window.__sent.filter((m) => m.type === 'cft-batch-start').length);
    await page.click('#cft-basket-confirm [data-cft-basket-confirm]');
    await page.waitForFunction((n) => window.__sent.filter((m) => m.type === 'cft-batch-start').length > n, before);
    const sent = await page.evaluate(() => window.__sent.filter((m) => m.type === 'cft-batch-start').pop());
    assert.deepEqual(sent.urls.sort(), ['https://civitai.com/models/2', 'https://civitai.com/models/3']);
    await page.waitForFunction(() => document.querySelector('#cft-selection-bar').dataset.selected === '0');
    assert.equal(await page.locator('.cft-pick.selected').count(), 0);
    assert.equal(await page.locator('#cft-selection-bar [data-cft-basket-send]').isVisible(), false, '提交后隐藏提交所选');
    console.log('OK 列表多选篮子与发送预检');

    const summary = await page.evaluate(() => new Promise((resolve) => {
      window.__listener({ __cft: true, to: 'content', type: 'listSummary' }, null, resolve);
    }));
    assert.equal(summary.ok, true);
    assert.equal(summary.today, 1);
    assert.equal(summary.trialPending, 1, '已测后只剩 3 号待测');
    assert.equal(summary.counts.update_available, 1);
    assert.equal(summary.health.status, 'ok');
    assert.equal(await page.evaluate(() => window.__cftListHealth().status), 'ok');
    assert.ok(await page.evaluate(() => window.__cftListHealth().badges >= 3));

    await page.setViewportSize({ width: 320, height: 900 });
    await page.waitForTimeout(150);
    const narrow = await page.evaluate(() => {
      const bar = document.getElementById('cft-selection-bar');
      const rect = bar.getBoundingClientRect();
      return { doc: document.documentElement.scrollWidth - document.documentElement.clientWidth, left: rect.left, right: rect.right, vw: document.documentElement.clientWidth };
    });
    assert.ok(narrow.doc <= 0 && narrow.left >= 0 && narrow.right <= narrow.vw + 0.5, '320px 不应溢出：' + JSON.stringify(narrow));
    assert.equal(errors.length, 0, '脚本错误：' + errors.join('\n'));
    console.log('OK 列表摘要、健康自检与 320px 窄屏');

    // 站点改版自检：4 个模型链接落在同一个大容器（卡片识别失败）
    const page2 = await browser.newPage({ viewport: { width: 1000, height: 900 } });
    const errors2 = [];
    page2.on('pageerror', (error) => errors2.push(error.message));
    const flat = Array.from({ length: 4 }, (_, i) => '<a href="https://civitai.com/models/' + (i + 1) + '">flat ' + (i + 1) + '</a> ').join('');
    await load(page2, flat);
    await page2.waitForFunction(() => document.querySelectorAll('[data-cft-health]').length === 1 && !document.querySelector('[data-cft-health]').hidden, null, { timeout: 15000 });
    const health = await page2.evaluate(() => window.__cftListHealth());
    assert.equal(health.status, 'drift', JSON.stringify(health));
    assert.ok(health.anchors === 4 && health.cards <= 1, JSON.stringify(health));
    await page2.click('[data-cft-health]');
    await page2.waitForFunction(() => /CFT 扩展诊断/.test(window.__copied) && /drift/.test(window.__copied));
    assert.equal(errors2.length, 0, '自检页脚本错误：' + errors2.join('\n'));
    console.log('OK 站点改版自检告警与一键复制诊断');

    // 模型搜索页（/search/models）：同属列表工作台——徽章、筛选条、勾选篮子都要生效
    const page3 = await browser.newPage({ viewport: { width: 1000, height: 900 } });
    const errors3 = [];
    page3.on('pageerror', (error) => errors3.push(error.message));
    await loadSearch(page3, searchCardsHtml());
    await page3.waitForFunction(() => document.querySelectorAll('.cft-list-status').length === 4, null, { timeout: 15000 });
    const searchFilterCount = (key) => page3.locator('#cft-selection-bar [data-cft-filter="' + key + '"] .cft-filter-count').textContent();
    assert.equal(await searchFilterCount('downloaded'), '1', '搜索页已下载计数');
    assert.equal(await searchFilterCount('not_downloaded'), '1', '搜索页未下载计数');
    assert.equal(await searchFilterCount('other_version'), '1', '搜索页「其他版本」要单独计数：' + await searchFilterCount('other_version'));
    assert.ok(!/状态未知/.test((await page3.locator('#cft-selection-bar').getAttribute('title')) || ''),
      'other_version 是确定结论，不能让底栏误报“状态未知”');
    const searchBadges = await page3.evaluate(() => {
      const out = {};
      for (const id of ['c11', 'c12', 'c13', 'c14']) {
        const card = document.getElementById(id);
        const frame = card.querySelector('.frame');
        const b = card.querySelector('.cft-list-status');
        out[id] = b ? { text: b.textContent, inFrame: frame.contains(b), pos: getComputedStyle(b).position } : null;
      }
      return out;
    });
    assert.ok(searchBadges.c11 && searchBadges.c11.text.includes('已下载'), JSON.stringify(searchBadges));
    assert.ok(searchBadges.c12 && searchBadges.c12.text.includes('未下载'), JSON.stringify(searchBadges));
    assert.ok(searchBadges.c13 && /有更新|↑/.test(searchBadges.c13.text), JSON.stringify(searchBadges));
    assert.ok(searchBadges.c14 && searchBadges.c14.text.includes('其他版本'), '搜索页其他版本徽章：' + JSON.stringify(searchBadges.c14));
    for (const id of ['c11', 'c12', 'c13', 'c14']) {
      assert.equal(searchBadges[id].inFrame, true, id + ' 徽章应挂在卡片外框内：' + JSON.stringify(searchBadges[id]));
      assert.equal(searchBadges[id].pos, 'absolute', id + ' 卡片无作者链接时应退回卡片内绝对定位：' + JSON.stringify(searchBadges[id]));
    }
    // 「其他版本」筛选只留 c14，再回全部
    await page3.click('#cft-selection-bar [data-cft-filter="other_version"]');
    await page3.waitForFunction(() => {
      const frames = [...document.querySelectorAll('.frame')];
      const visible = frames.filter((f) => !f.classList.contains('cft-filtered-out'));
      return visible.length === 1 && visible[0].closest('.cDkATW_wrapper').id === 'c14';
    }, null, { timeout: 5000 });
    await page3.click('#cft-selection-bar [data-cft-filter="all"]');
    await page3.waitForFunction(() => document.querySelectorAll('.frame.cft-filtered-out').length === 0);
    assert.equal(await page3.locator('.cft-pick').count(), 4, '搜索页每张卡也有勾选框');
    await page3.click('#c12 .cft-pick');
    await page3.waitForFunction(() => document.querySelector('#cft-selection-bar [data-cft-basket-send]').textContent === '提交所选 (1)');
    await page3.click('#cft-selection-bar [data-cft-basket-send]');
    await page3.waitForSelector('#cft-basket-confirm');
    const searchConfirm = await page3.locator('#cft-basket-confirm').textContent();
    assert.ok(searchConfirm.includes('Search Beta'), '搜索页卡片没有文本链接，标题应取链接 aria-label：' + searchConfirm);
    await page3.keyboard.press('Escape');
    await page3.waitForFunction(() => !document.getElementById('cft-basket-confirm'));
    // 搜索词/筛选变化只改查询串（卡片节点被复用、不触发 childList）：路由签名带 search，仍要重扫换徽章
    await page3.evaluate(() => {
      history.pushState({}, '', '/search/models?query=beta');
      const a = document.querySelector('#c11 a');
      a.setAttribute('href', '/models/11/model-11?modelVersionId=1141');
      const now = Date.now();
      window.__entries['version:1141'] = { key: 'version:1141', modelId: '11', versionId: '1141', state: 'not_downloaded', matched: 'none', checkedAt: now };
      window.__cache.entries = window.__entries;
    });
    await page3.waitForFunction(() => {
      const b = document.querySelector('#c11 .cft-list-status');
      return b && b.textContent.includes('未下载');
    }, null, { timeout: 6000 });
    assert.equal(await page3.locator('#c11 .cft-list-status').count(), 1, '换版本后同一张卡只留一枚徽章');
    // 卡片节点被站点复用给另一模型（href 变了、节点没换）：旧模型徽章必须清掉，不能一卡两枚或张冠李戴
    await page3.evaluate(() => {
      const now = Date.now();
      window.__entries['version:9901'] = { key: 'version:9901', modelId: '99', versionId: '9901', state: 'not_downloaded', matched: 'none', checkedAt: now };
      window.__cache.entries = window.__entries;
      document.querySelector('#c11 a').setAttribute('href', '/models/99/other-model?modelVersionId=9901');
      history.pushState({}, '', '/search/models?query=gamma');
    });
    await page3.waitForFunction(() => {
      const b = document.querySelector('#c11 .cft-list-status');
      return b && b.dataset.cftModelId === '99' && b.textContent.includes('未下载');
    }, null, { timeout: 8000 });
    const reused = await page3.evaluate(() => ({
      count: document.querySelectorAll('#c11 .cft-list-status').length,
      stale: document.querySelectorAll('#c11 .cft-list-status[data-cft-model-id="11"]').length,
      other: document.querySelector('#cft-selection-bar [data-cft-filter="other_version"] .cft-filter-count').textContent,
      not: document.querySelector('#cft-selection-bar [data-cft-filter="not_downloaded"] .cft-filter-count').textContent,
    }));
    assert.equal(reused.count, 1, '跨模型复用后同一张卡只留一枚徽章：' + JSON.stringify(reused));
    assert.equal(reused.stale, 0, '旧模型 11 的徽章必须被清掉：' + JSON.stringify(reused));
    assert.equal(reused.not, '2', '新模型未下载计数：' + JSON.stringify(reused));
    assert.equal(reused.other, '1', '其他版本计数不受复用影响：' + JSON.stringify(reused));
    // 新模型暂时没有状态（离线/未缓存 → 不走 render）时也要摘掉陈旧徽章
    await page3.evaluate(() => {
      document.querySelector('#c12 a').setAttribute('href', '/models/98/no-status-model?modelVersionId=9801');
      history.pushState({}, '', '/search/models?query=delta');
    });
    await page3.waitForFunction(() => document.querySelectorAll('#c12 .cft-list-status').length === 0, null, { timeout: 8000 });
    assert.equal(errors3.length, 0, '搜索页脚本错误：' + errors3.join('\n'));
    console.log('OK 搜索模型页（/search/models）：徽章 / 筛选条 / 勾选篮子 / 查询串变化重扫 / 节点复用清旧徽章');

    // 个人主页模型列表（/user/<名字> 与 /user/<名字>/models）：同一套列表工作台；SPA 切到图片标签页要撤掉，切回来要恢复
    const page4 = await browser.newPage({ viewport: { width: 1000, height: 900 } });
    const errors4 = [];
    page4.on('pageerror', (error) => errors4.push(error.message));
    await loadProfile(page4, profileCardsHtml());
    await page4.waitForFunction(() => document.querySelectorAll('.cft-list-status').length === 2, null, { timeout: 15000 });
    const profileFilterCount = (key) => page4.locator('#cft-selection-bar [data-cft-filter="' + key + '"] .cft-filter-count').textContent();
    assert.equal(await profileFilterCount('downloaded'), '1', '个人主页已下载计数');
    assert.equal(await profileFilterCount('not_downloaded'), '1', '个人主页未下载计数');
    const profileBadges = await page4.evaluate(() => ['c21', 'c22'].map((id) => {
      const card = document.getElementById(id);
      const b = card.querySelector('.cft-list-status');
      return b ? { text: b.textContent, inFrame: card.querySelector('.frame').contains(b), pos: getComputedStyle(b).position } : null;
    }));
    assert.ok(profileBadges[0] && profileBadges[0].text.includes('已下载'), JSON.stringify(profileBadges));
    assert.ok(profileBadges[1] && profileBadges[1].text.includes('未下载'), JSON.stringify(profileBadges));
    assert.equal(profileBadges[0].inFrame && profileBadges[1].inFrame, true, '徽章挂在卡片外框内');
    assert.equal(profileBadges[0].pos, 'absolute', '个人主页卡片无作者链接时同样绝对定位兜底');
    assert.equal(await page4.locator('.cft-pick').count(), 2, '个人主页卡片也有勾选框');
    // 作者链接落点是裸主页 /user/<名字>（不带 /models），仍按列表页工作
    await page4.evaluate(() => history.pushState({}, '', '/user/VelvetS'));
    await page4.waitForTimeout(1200);
    assert.equal(await page4.locator('#cft-selection-bar').count(), 1, '裸个人主页仍保留筛选条');
    assert.equal(await page4.locator('.cft-list-status').count(), 2, '裸个人主页仍贴徽章');
    // 切到个人主页图片标签页：不是列表页，撤掉筛选条与徽章
    await page4.evaluate(() => history.pushState({}, '', '/user/VelvetS/images'));
    await page4.waitForFunction(() => !document.getElementById('cft-selection-bar') && document.querySelectorAll('.cft-list-status').length === 0, null, { timeout: 8000 });
    // 切回模型标签页：重新接管
    await page4.evaluate(() => history.pushState({}, '', '/user/VelvetS/models'));
    await page4.waitForFunction(() => document.querySelectorAll('.cft-list-status').length === 2 && document.getElementById('cft-selection-bar'), null, { timeout: 8000 });
    assert.equal(errors4.length, 0, '个人主页脚本错误：' + errors4.join('\n'));
    console.log('OK 个人主页模型列表（/user/<名字>[/models]）：徽章 / 筛选条 / 勾选框生效，SPA 离开撤销、回来恢复');
  } finally {
    await browser.close();
  }
})().catch((e) => { console.error(e); process.exit(1); });