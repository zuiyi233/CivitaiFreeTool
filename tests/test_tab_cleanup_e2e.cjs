/*
 * 真扩展回归：把 chrome-extension 作为 unpacked extension 载入 Chromium，
 * 用 47531 的本机假桥收 POST /api/ext/tabs，验证新协议、媒体页索引与关闭回执。
 *
 * 运行：PLAYWRIGHT_PATH=<playwright 路径> node tests/test_tab_cleanup_e2e.cjs
 * 没有 Playwright / 47531 被真实 CFT 占用 / 浏览器不支持扩展时 SKIP，不伪装通过。
 */
const assert = require('assert/strict');
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');

const root = path.resolve(__dirname, '..');
const pwPath = process.env.PLAYWRIGHT_PATH
  || path.join(root, '.tools', 'node_modules', 'playwright');
let chromium;
try { ({ chromium } = require(pwPath)); } catch (e) {
  console.log('SKIP 真扩展 E2E：playwright 不可用（' + pwPath + '）：' + e.message);
  process.exit(0);
}

const PORT = 47531;
let server = null;
let received = [];
let closeCommand = null;
let commandResult = null;
let lastPayload = null;

function startFakeBridge() {
  return new Promise((resolve, reject) => {
    server = http.createServer((req, res) => {
      const headers = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Headers': 'Content-Type',
        'Access-Control-Allow-Methods': 'POST, GET, OPTIONS',
        'Content-Type': 'application/json; charset=utf-8',
      };
      if (req.method === 'OPTIONS') { res.writeHead(204, headers); res.end(); return; }
      let body = '';
      req.on('data', (chunk) => { body += chunk; });
      req.on('end', () => {
        if (req.url === '/api/ext/tabs' && req.method === 'POST') {
          let data = {};
          try { data = JSON.parse(body || '{}'); } catch (_) {}
          received.push(data);
          if (data.media && data.media.length) lastPayload = data;
          if (data.command_result) commandResult = data.command_result;
          const out = { ok: true, bridge: { protocol: 2, features: ['media', 'media_ledger', 'close', 'safety'] } };
          const image = (data.media || []).find((row) => row.kind === 'image' && row.imageId === '789');
          if (!closeCommand && image) {
            closeCommand = { id: 1, tab_ids: [image.tabId], force: true };
            out.tab_close = closeCommand;
          }
          res.writeHead(200, headers); res.end(JSON.stringify(out)); return;
        }
        if (req.url === '/api/health') {
          res.writeHead(200, headers); res.end(JSON.stringify({
            ok: true, app: 'CivitaiFreeTool', version: '2.13.7',
            tab_cleanup: { protocol: 2, features: ['media', 'media_ledger', 'close', 'safety'] },
          })); return;
        }
        if (req.url === '/api/ext/tabs/policy' && req.method === 'GET') {
          res.writeHead(200, headers); res.end(JSON.stringify({ ok: true,
            policy: { auto_close: false, grace_s: 30, require_downloaded: true,
              skip_pinned: true, skip_active: true, skip_audible: true, keep_last_tab: true } })); return;
        }
        if (req.url === '/api/ext/tabs/policy' && req.method === 'POST') {
          res.writeHead(200, headers); res.end(JSON.stringify({ ok: true, policy: { auto_close: true } })); return;
        }
        if (req.url.startsWith('/api/ext/tabs') && req.method === 'GET') {
          const media = ((lastPayload && lastPayload.media) || []).map((row) => Object.assign({}, row,
            { downloaded: true, archived: false, cleanable: true, ledger_status: 'downloaded' }));
          res.writeHead(200, headers); res.end(JSON.stringify({ ok: true, media,
            bridge: { protocol: 2, features: ['media', 'media_ledger', 'close', 'safety'] } })); return;
        }
        res.writeHead(404, headers); res.end('{}');
      });
    });
    server.once('error', (e) => reject(e));
    server.listen(PORT, '127.0.0.1', () => resolve());
  });
}

async function main() {
  try {
    await startFakeBridge();
  } catch (e) {
    console.log('SKIP 真扩展 E2E：47531 已被占用（' + e.code + '），先关闭真实 CFT 再跑');
    return;
  }
  const ext = path.join(root, 'chrome-extension');
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), 'cft-ext-e2e-'));
  let context = null;
  try {
    const headless = process.env.CFT_E2E_HEADLESS === '1';
    const launch = {
      headless,
      args: [
        '--disable-extensions-except=' + ext,
        '--load-extension=' + ext,
        '--no-first-run',
      ],
    };
    // 本机验收可指定已安装的 Edge/Chrome，避免为了一个回归再下载 Playwright 自带版本；
    // CI 不设该变量，仍用 playwright 自带的 Chromium。
    if (process.env.CFT_E2E_CHROME) launch.executablePath = process.env.CFT_E2E_CHROME;
    context = await chromium.launchPersistentContext(userData, launch);
    const route = async (page) => page.route('https://civitai.com/**', (r) => r.fulfill({
      status: 200, contentType: 'text/html',
      body: '<!doctype html><html><head><title>E2E | Civitai</title></head><body>fixture</body></html>',
    }));
    const model = await context.newPage();
    await route(model);
    await model.goto('https://civitai.com/models/123/e2e?modelVersionId=456');
    const image = await context.newPage();
    await route(image);
    await image.goto('https://civitai.com/images/789');
    // 等 SW 完成首轮索引；最多 15s
    for (let i = 0; i < 30 && !received.some((p) => p.protocol === 2 && (p.media || []).some((row) => row.imageId === '789')); i += 1) {
      await new Promise((r) => setTimeout(r, 500));
    }
    const payload = received.find((p) => p.protocol === 2 && (p.media || []).some((row) => row.imageId === '789'));
    assert(payload, '测试扩展没有向桥上报索引（可能被真实浏览器的旧扩展抢占 47531）');
    assert.equal(payload.protocol, 2);
    assert(payload.features.includes('media_ledger'));
    assert(payload.media && payload.media.some((row) => row.kind === 'image' && row.imageId === '789'),
      '媒体页没有进入索引');
    // 等关闭指令执行并回传
    for (let i = 0; i < 30 && !commandResult; i += 1) await new Promise((r) => setTimeout(r, 500));
    assert(commandResult, '扩展没有回传关闭回执');
    assert(commandResult.closed.length >= 1, '关闭回执里没有 closed');
    assert.equal(image.isClosed(), true, '图片页没有被真正关闭');

    // 再开一张图片页，验证弹层确实有媒体清理状态区（不依赖静态 HTML）
    const second = await context.newPage();
    await route(second);
    await second.goto('https://civitai.com/images/790');
    for (let i = 0; i < 20 && !((lastPayload && lastPayload.media) || []).some((row) => row.imageId === '790'); i += 1) {
      await new Promise((r) => setTimeout(r, 500));
    }
    const sw = context.serviceWorkers().find((w) => w.url().startsWith('chrome-extension://'));
    assert(sw, '找不到扩展 service worker');
    const extensionId = new URL(sw.url()).host;
    const popup = await context.newPage();
    await popup.goto('chrome-extension://' + extensionId + '/popup.html');
    await popup.waitForSelector('#mediaCleanupPanel:not([hidden])', { timeout: 15000 });
    const summary = await popup.locator('#mediaCleanupSummary').innerText();
    assert(/媒体页\s+\d+/.test(summary), '弹层没有显示媒体页数量：' + summary);
    const auto = popup.locator('#mediaCleanupAuto');
    assert.equal(await auto.count(), 1, '弹层没有自动清理开关');
    await popup.waitForSelector('#mediaCleanupList .dl-state', { timeout: 10000 });
    const badges = await popup.locator('#mediaCleanupList .dl-state').allInnerTexts();
    assert(badges.some((text) => text.includes('已下载')), '弹层没有逐行账本徽章：' + badges.join(','));
    assert.equal(await popup.locator('#mediaCleanupReopen').count(), 1, '弹层没有重开最近关闭入口');
    const shotDir = path.join(root, '.test_tmp');
    fs.mkdirSync(shotDir, { recursive: true });
    try {
      await popup.bringToFront();
      await popup.screenshot({ path: path.join(shotDir, 'tab-cleanup-popup.png') });
    } catch (e) {
      // 截图只是验收留档；xvfb/Chromium 偶发无法抓帧时不让行为回归误报失败。
      console.warn('WARN 真扩展 E2E：弹层截图失败（行为断言已通过）：' + ((e && e.message) || e));
    }
    await popup.close();
    console.log('PASSED 真扩展 E2E：协议/媒体索引/关闭回执/弹层状态');
  } finally {
    if (context) await context.close().catch(() => {});
    if (server) server.close();
    fs.rmSync(userData, { recursive: true, force: true });
  }
}

main().catch((e) => {
  console.error('FAIL 真扩展 E2E：' + (e && e.stack || e));
  if (server) server.close();
  process.exitCode = 1;
});
