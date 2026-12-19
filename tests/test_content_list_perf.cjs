/* 模型列表页性能回归：懒加载图片与滚动不能触发整页重扫/强制布局。
 *
 * 现象（用户反馈）：C 站模型列表滚到五六页后，图片加载越来越慢、越来越卡。
 * 原因是列表状态脚本对每次 DOM 插入（含懒加载的 <img>）都排一次扫描，每次扫描
 * 对每张卡片读 getBoundingClientRect（强制布局），页数越多越慢。
 *
 * 这个测试用真浏览器断言三件事：
 *   1) 只插入图片（不带模型链接）不排扫描；
 *   2) IntersectionObserver 回调过之后，新增卡片不再逐张读几何（layoutReads 不随卡片数增长）；
 *   3) 新卡片滚动到视口后仍会补上状态徽章（优化不能把功能关掉）。
 *
 * 跑法：PLAYWRIGHT_PATH=... PLAYWRIGHT_BROWSERS_PATH=... node tests/test_content_list_perf.cjs
 */
const fs = require('fs'), path = require('path'), assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
const pwCandidates = [
  process.env.PLAYWRIGHT_PATH,
  path.join(root, '.tools', 'node_modules', 'playwright'),
  path.join(root, 'node_modules', 'playwright'),
].filter(Boolean);
process.env.PLAYWRIGHT_BROWSERS_PATH = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
let chromium = null;
for (const candidate of pwCandidates) {
  try { ({ chromium } = require(candidate)); break; } catch (_) { /* 试下一个 */ }
}
if (!chromium) {
  console.log('SKIP 列表页性能：playwright 不可用（试过 ' + pwCandidates.join(' / ') + '）');
  process.exit(0);
}

const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');
const PAGE = (count) => `<!doctype html><html><head><meta charset="utf-8">
<style>body{margin:0}article{display:flex;gap:8px;padding:6px;border-bottom:1px solid #eee;position:relative}
article img{width:96px;height:96px;background:#ddd}</style></head><body>
<div id="feed">${Array.from({ length: count }, (_, i) => `
<article class="card" data-model="${1000 + i}"><a href="/models/${1000 + i}"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a>
<div><b>Model ${i}</b></div><div class="meta"><a href="/user/u${i}">user${i}</a></div></article>`).join("")}</div></body></html>`;

function installMocks() {
  window.__scans = 0;
  window.__layoutReads = 0;
  const qsa = Document.prototype.querySelectorAll;
  Document.prototype.querySelectorAll = function (sel) {
    if (String(sel).indexOf('/models/') >= 0) window.__scans++;
    return qsa.apply(this, arguments);
  };
  const rect = Element.prototype.getBoundingClientRect;
  Element.prototype.getBoundingClientRect = function () {
    window.__layoutReads++;
    return rect.apply(this, arguments);
  };
  const entries = {};
  for (let i = 1000; i <= 1100; i++) {
    entries[`model:${i}`] = { key: `model:${i}`, state: 'downloaded', checkedAt: Date.now(),
      local: { model_name: `m${i}`, version_label: 'v1' } };
  }
  for (let i = 20000; i <= 20040; i++) {
    entries[`model:${i}`] = { key: `model:${i}`, state: 'downloaded', checkedAt: Date.now(),
      local: { model_name: `m${i}`, version_label: 'v1' } };
  }
  for (const n of [1005, 1006]) {
    entries[`model:${n}`] = { key: `model:${n}`, state: 'not_downloaded', checkedAt: Date.now() };
  }
  entries['model:30001'] = { key: 'model:30001', state: 'downloaded', checkedAt: Date.now(),
    local: { model_name: 'fallback', version_label: 'v1' } };
  for (const n of [40001, 40002]) {
    entries[`model:${n}`] = { key: `model:${n}`, state: 'downloaded', checkedAt: Date.now(),
      local: { model_name: `dup${n}`, version_label: 'v1' } };
  }
  const store = { cftModelStatusV1: { version: 1, savedAt: Date.now(), entries } };
  window.__batchSent = [];
  window.chrome = {
    runtime: {
      lastError: null,
      sendMessage(msg, cb) {
        if (msg && msg.type === 'cft-batch-start') {
          window.__batchSent.push(msg.urls || []);
          setTimeout(() => cb({ ok: true, job: { items: (msg.urls || []).map((u) => ({ url: u, status: 'sent' })) } }), 2);
          return;
        }
        if (msg && msg.__cft === true && msg.type === 'modelStatusQuery') {
          const byKey = {};
          const items = (msg.payload && msg.payload.items) || [];
          for (const item of items) {
            const cur = entries[item.key];
            if (!cur) continue;
            // 手动重查（refresh:true）时把 1005 改成已下载，模拟桌面端返回的新状态
            byKey[item.key] = (item.key === 'model:1005' && msg.payload.refresh === true)
              ? Object.assign({}, cur, { state: 'downloaded', checkedAt: Date.now() })
              : cur;
            entries[item.key] = byKey[item.key];
          }
          setTimeout(() => cb({ ok: true, byKey, items: Object.values(byKey),
            cacheAt: Date.now(), offline: false }), 2);
          return;
        }
        setTimeout(() => cb({ ok: true, byKey: {} }), 2);
      },
      onMessage: { addListener() {} },
    },
    storage: {
      local: {
        get(key, cb) { setTimeout(() => cb({ [key]: store[key] }), 1); },
        set(_v, cb) { if (typeof cb === 'function') cb(); },
        remove(_k, cb) { if (typeof cb === 'function') cb(); },
      },
      onChanged: { addListener() {} },
    },
  };
}

(async () => {
  let passed = 0;
  const ok = (msg) => { passed++; console.log('OK ' + msg); };
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    await page.route('https://civitai.com/**', (route) =>
      route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', body: PAGE(100) }));
    await page.addInitScript(installMocks);
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('https://civitai.com/models');
    await page.addStyleTag({ content: read('chrome-extension/content/content.css') });
    await page.addScriptTag({ content: read('chrome-extension/lib/util.js') });
    await page.addScriptTag({ content: read('chrome-extension/lib/log.js') });
    await page.addScriptTag({ content: read('chrome-extension/lib/model-status.js') });
    await page.addScriptTag({ content: read('chrome-extension/content/list-status.js') });
    await page.waitForTimeout(1600);

    const badges = await page.locator('.cft-list-status').count();
    assert.ok(badges > 0, '首屏卡片应贴出状态徽章，实际 ' + badges);
    ok('首屏卡片贴出状态徽章（' + badges + ' 枚）');

    // 徽章应贴在作者链接右边（内联），不再绝对定位盖住站点按钮
    const place = await page.evaluate(() => {
      const card = document.querySelector('#feed article.card');
      const b = card && card.querySelector('.cft-list-status');
      if (!b) return null;
      const prev = b.previousElementSibling;
      return { href: prev ? prev.getAttribute('href') : '', pos: getComputedStyle(b).position };
    });
    assert.ok(place && /^\/user\//.test(place.href), '徽章应紧跟在作者链接后面，实际 ' + JSON.stringify(place));
    assert.equal(place.pos, 'static', '作者旁的内联徽章不应绝对定位');
    ok('徽章贴在作者名右侧（内联，不遮站点按钮）');

    const beforeImages = await page.evaluate(() => ({ scans: window.__scans, reads: window.__layoutReads }));
    await page.evaluate(() => {
      const cards = document.querySelectorAll('#feed article');
      for (let i = 0; i < 300; i++) {
        const img = document.createElement('img');
        img.src = 'data:image/gif;base64,R0lGODlhAQABAAAAACw=';
        cards[i % cards.length].appendChild(img);
      }
    });
    await page.waitForTimeout(1200);
    const afterImages = await page.evaluate(() => ({ scans: window.__scans, reads: window.__layoutReads }));
    assert.equal(afterImages.scans - beforeImages.scans, 0,
      '只插入图片不应触发列表扫描，实际 ' + (afterImages.scans - beforeImages.scans));
    assert.equal(afterImages.reads - beforeImages.reads, 0,
      '只插入图片不应读布局，实际 ' + (afterImages.reads - beforeImages.reads));
    ok('插入 300 张图片：0 次扫描、0 次布局读取');

    const beforeCards = await page.evaluate(() => ({ scans: window.__scans, reads: window.__layoutReads }));
    await page.evaluate(() => {
      const feed = document.getElementById('feed');
      const frag = document.createDocumentFragment();
      for (let i = 0; i < 40; i++) {
        const n = 20000 + i;
        const card = document.createElement('article');
        card.className = 'card';
        card.dataset.model = String(n);
        card.innerHTML = `<a href="/models/${n}"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a><div>M${i}</div>`;
        frag.appendChild(card);
      }
      feed.appendChild(frag);
    });
    await page.waitForTimeout(1600);
    const afterCards = await page.evaluate(() => ({ scans: window.__scans, reads: window.__layoutReads }));
    assert.ok(afterCards.scans - beforeCards.scans >= 1, '新增卡片应触发一次扫描');
    assert.ok(afterCards.scans - beforeCards.scans <= 4,
      '新增卡片不应反复重扫，实际 ' + (afterCards.scans - beforeCards.scans));
    assert.equal(afterCards.reads - beforeCards.reads, 0,
      'IO 回调过之后新增卡片不应逐张读几何，实际 ' + (afterCards.reads - beforeCards.reads));
    ok('新增 40 张卡片：扫描 ' + (afterCards.scans - beforeCards.scans) + ' 次、0 次布局读取');

    await page.evaluate(() => {
      const card = document.querySelector('article[data-model="20010"]');
      if (card) card.scrollIntoView({ block: 'center' });
    });
    await page.waitForTimeout(1800);
    const badgeOnNewCard = await page.evaluate(() =>
      !!document.querySelector('article[data-model="20010"] .cft-list-status'));
    assert.equal(badgeOnNewCard, true, '滚动到新卡片后应补贴徽章（优化不能关掉功能）');
    ok('滚到新卡片后补贴徽章');

    // 列表工具栏：重查本页 + 一键发送本页未下载
    await page.evaluate(() => document.querySelector('article[data-model="1005"]').scrollIntoView({ block: 'center' }));
    await page.waitForTimeout(900);
    const barBefore = await page.evaluate(() => {
      const send = document.querySelector('[data-cft-send]');
      const refresh = document.querySelector('[data-cft-refresh]');
      const counts = [...document.querySelectorAll('#cft-selection-bar [data-cft-filter]')]
        .map((b) => [b.getAttribute('data-cft-filter'), b.querySelector('.cft-filter-count').textContent]);
      return { sendText: send && send.textContent, sendHidden: send && send.hidden,
        refreshText: refresh && refresh.textContent, counts };
    });
    assert.equal(barBefore.sendHidden, false, '有未下载项时“发送未下载”应可见');
    assert.equal(barBefore.sendText, '发送未下载 (2)', '按钮带未下载计数，实际 ' + barBefore.sendText);
    assert.equal(barBefore.refreshText, '重查', '重查按钮初始文案');
    ok('列表工具栏显示未下载计数与重查入口');

    await page.click('[data-cft-refresh]');
    await page.waitForFunction(() => {
      const note = document.querySelector('#cft-selection-bar .cft-bar-note');
      return note && !note.hidden && /已重查/.test(note.textContent);
    }, null, { timeout: 5000 });
    const barAfter = await page.evaluate(() => ({
      sendText: document.querySelector('[data-cft-send]').textContent,
      note: document.querySelector('#cft-selection-bar .cft-bar-note').textContent,
      badge: (document.querySelector('article[data-model="1005"] .cft-list-status') || {}).textContent || '',
    }));
    assert.equal(barAfter.sendText, '发送未下载 (1)', '重查后 1005 变已下载，未下载计数应减一');
    assert.ok(barAfter.note.includes('已重查'), '重查完成要有结果提示：' + barAfter.note);
    assert.ok(barAfter.badge.includes('已下载'), '重查结果要直接反映到徽章：' + barAfter.badge);
    ok('重查本页：忽略缓存查询并刷新徽章与计数');

    await page.click('[data-cft-send]');
    await page.waitForFunction(() => {
      const note = document.querySelector('#cft-selection-bar .cft-bar-note');
      return (window.__batchSent || []).length === 1 && note && /已提交 1 个/.test(note.textContent);
    }, null, { timeout: 5000 });
    const sent = await page.evaluate(() => ({ urls: window.__batchSent[0],
      note: document.querySelector('#cft-selection-bar .cft-bar-note').textContent }));
    assert.deepEqual(sent.urls, ['https://civitai.com/models/1006'], '只提交确认未下载的模型：' + JSON.stringify(sent.urls));
    assert.ok(sent.note.includes('已提交 1 个'), '提交后要有结果提示：' + sent.note);
    ok('发送未下载：只把未下载项交给 CFT 批量接口');

    // 兜底：没有作者链接的卡片仍要贴徽章（退回右上角绝对定位）
    const fallback = await page.evaluate(async () => {
      const card = document.createElement('article');
      card.className = 'card';
      card.id = 'no-author';
      card.innerHTML = '<a href="/models/30001"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a><div>No author</div>';
      document.getElementById('feed').appendChild(card);
      card.scrollIntoView({ block: 'center' });
      window.dispatchEvent(new Event('resize'));
      await new Promise((r) => setTimeout(r, 1600));
      const b = card.querySelector('.cft-list-status');
      return b ? { pos: getComputedStyle(b).position, text: b.textContent } : null;
    });
    assert.ok(fallback, '没有作者链接的卡片也要贴徽章');
    assert.equal(fallback.pos, 'absolute', '兜底档应为绝对定位');
    ok('无作者链接时退回右上角兜底');

    // 当前 C 站卡片结构：内容层 [data-card-hover] 包在圆角外框里；作者行隐藏时不能把徽章塞进看不见的作者旁
    const liveDom = await page.evaluate(async () => {
      const feed = document.getElementById('feed');
      const card = document.createElement('div');
      card.id = 'live-card';
      card.className = 'rounded-md border-gray-3 overflow-hidden';
      card.style.cssText = 'width:260px;margin:8px 0';
      card.innerHTML = '<div data-card-hover="true" class="qD4-9G_content">'
        + '<a href="/models/20035"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a></div>'
        + '<div class="author-row" style="display:none"><a href="/user/hidden">hidden</a></div>';
      feed.appendChild(card);
      card.scrollIntoView({ block: 'center' });
      window.dispatchEvent(new Event('resize'));
      await new Promise((r) => setTimeout(r, 1600));
      const badges = [...card.querySelectorAll('.cft-list-status')];
      return {
        count: badges.length,
        parentId: badges[0] && badges[0].parentElement && badges[0].parentElement.id,
        pos: badges[0] ? getComputedStyle(badges[0]).position : null,
        cardPos: getComputedStyle(card).position,
      };
    });
    assert.equal(liveDom.count, 1, '当前站点卡片结构应贴出一枚徽章');
    assert.equal(liveDom.parentId, 'live-card', '徽章应挂在圆角卡片外框，而不是内层内容区');
    assert.equal(liveDom.pos, 'absolute', '作者行隐藏时应退回绝对定位兜底');
    assert.equal(liveDom.cardPos, 'relative', '绝对定位兜底应给卡片补 position:relative');
    ok('当前站点卡片 DOM + 隐藏作者行：徽章挂外框并自动兜底可见');

    // 一张可视卡片里有两个模型链接（封面 + 标题）时，两个链接最近的卡片容器可能不是同一个；
    // 以前会各贴一枚，右上角叠着看不出来，改成作者名旁的内联档后变成两枚。这里钉住只留一枚。
    const duo = await page.evaluate(async () => {
      const feed = document.getElementById('feed');
      const card = document.createElement('div');
      card.id = 'duo-card';
      card.className = 'mantine-Card-root';
      card.innerHTML = '<div class="mantine-Card-inner"><a href="/models/40001?modelVersionId=40001">title</a></div>'
        + '<a href="/models/40001"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a>'
        + '<div class="meta"><a href="/user/duo">duo</a></div>';
      feed.appendChild(card);
      card.scrollIntoView({ block: 'center' });
      window.dispatchEvent(new Event('resize'));
      await new Promise((r) => setTimeout(r, 1800));
      const badges = [...card.querySelectorAll('.cft-list-status')];
      return {
        count: badges.length,
        pos: badges[0] ? getComputedStyle(badges[0]).position : null,
        afterAuthor: !!(badges[0] && badges[0].previousElementSibling
          && badges[0].previousElementSibling.getAttribute('href') === '/user/duo'),
      };
    });
    assert.equal(duo.count, 1, '同一张卡片的两个模型链接只应贴一枚徽章，实际 ' + duo.count);
    assert.equal(duo.pos, 'static', '唯一那枚应内联在作者名旁');
    assert.equal(duo.afterAuthor, true, '徽章应紧跟在作者链接之后');
    ok('卡片有两个模型链接时只贴一枚徽章');

    // 卡片里同时有顶部悬停遮罩的作者链接和底部作者行时，徽章要跟底部那个（作者名旁），不是遮罩头像。
    const twoUsers = await page.evaluate(async () => {
      const feed = document.getElementById('feed');
      const card = document.createElement('article');
      card.id = 'two-users';
      card.className = 'card';
      card.style.display = 'block';
      card.innerHTML = '<a href="/models/40002"><img src="data:image/gif;base64,R0lGODlhAQABAAAAACw="></a>'
        + '<div class="overlay"><a href="/user/header">header</a></div>'
        + '<div class="meta"><a href="/user/footer">footer</a></div>';
      feed.appendChild(card);
      card.scrollIntoView({ block: 'center' });
      window.dispatchEvent(new Event('resize'));
      await new Promise((r) => setTimeout(r, 1800));
      const b = card.querySelector('.cft-list-status');
      return { count: card.querySelectorAll('.cft-list-status').length,
        after: b && b.previousElementSibling ? b.previousElementSibling.textContent : null };
    });
    assert.equal(twoUsers.count, 1, '一张卡片只应有一枚徽章');
    assert.equal(twoUsers.after, 'footer', '徽章应贴在卡片底部的作者行，而不是顶部遮罩链接');
    ok('多个作者链接时贴在底部作者行');

    // 扩展重载后 background 用 chrome.scripting.executeScript 把同一批文件补注回已打开页面；
    // 重复求值必须幂等（顶层 const 曾抛 Identifier 'LOG_STORAGE_KEY' has already been declared）。
    for (const rel of ['chrome-extension/lib/util.js', 'chrome-extension/lib/log.js',
      'chrome-extension/lib/model-status.js', 'chrome-extension/content/list-status.js']) {
      await page.addScriptTag({ content: read(rel) });
    }
    await page.waitForTimeout(400);
    assert.deepEqual(errors, [], '重复注入同一批内容脚本不应报错');
    const afterReinject = await page.evaluate(() => ({
      badges: document.querySelectorAll('.cft-list-status').length,
      hasLog: !!(globalThis.CFT && globalThis.CFT.log && typeof globalThis.CFT.log.read === 'function'),
    }));
    assert.equal(afterReinject.hasLog, true, '重复注入后 CFT.log 仍在');
    assert.ok(afterReinject.badges >= 11, '重复注入不应清掉已有徽章');
    ok('重复注入同一批脚本不报错（扩展重载补注场景）');

    assert.deepEqual(errors, [], 'no page errors');
    console.log('PASSED ' + passed);
  } finally {
    await browser.close();
  }
})().catch((err) => { console.error(err && err.stack || err); process.exit(1); });
