/* 通用直链下载 UI：新建下载、批量直链、抓取页面链接、剪贴板提示、完成后动作、速度曲线与单任务限速。
   隔离 fixture，不访问真实网络/磁盘/用户数据。 */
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
    res.setHeader('Content-Type', p.endsWith('.js') ? 'application/javascript' : p.endsWith('.css') ? 'text/css' : 'text/html; charset=utf-8');
    res.end(b);
  });
});
let passed = 0; const ok = (s) => { passed++; console.log('OK ' + s); };

(async () => {
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.stack || e.message));
    await page.addInitScript(init);
    await page.goto('http://127.0.0.1:' + server.address().port);
    await page.waitForFunction(() => window.__ready);
    await page.locator('#obMask').evaluate((e) => { e.style.display = 'none'; });
    await page.evaluate(() => {
      window.fixtureDirect = [];
      window.fixtureGrab = [];
      window.fixtureClipboard = { enabled: true, urls: [] };
      window.fixturePower = { ok: true, action: 'none', countdown_s: 0, fired: false, message: '' };
      window.fixtureSpeed = [];
      window.fixtureDismissed = [];
      window.fixtureTasks = [];
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        window.fixtureCalls.push({ method, args });
        if (method === 'add_direct_downloads') {
          const urls = Array.isArray(args[0]) ? args[0] : [];
          window.fixtureDirect.push({ urls, options: args[1] || {} });
          return { ok: true, added: urls.length, failed: 0, msg: '已加入 ' + urls.length + ' 条直链',
            items: urls.map((u) => ({ url: u, ok: true, msg: '已加入', filename: u.split('/').pop() })) };
        }
        if (method === 'grab_page_links') return { ok: true, links: window.fixtureGrab };
        if (method === 'get_clipboard_candidate') return window.fixtureClipboard;
        if (method === 'dismiss_clipboard_urls') { window.fixtureDismissed.push(args[0]); return { ok: true }; }
        if (method === 'set_power_action') { window.fixturePower = { ok: true, action: args[0], countdown_s: 0, fired: false, message: '' }; return { ok: true, msg: '已设置完成后动作' }; }
        if (method === 'get_power_state') return window.fixturePower;
        if (method === 'cancel_power_action') { window.fixturePower = { ok: true, action: 'none', countdown_s: 0, fired: false, message: '' }; return { ok: true }; }
        if (method === 'set_task_speed_limit') { window.fixtureSpeed.push(args); return { ok: true, msg: '已设置单任务限速 ' + args[1] + ' KB/s' }; }
        if (method === 'get_tasks') return window.fixtureTasks;
        return original(method, ...args);
      };
    });

    // 1. 新建下载对话框：多链接 + 保存目录 + Referer/Cookie/限速
    await page.evaluate(() => { switchPage('download'); window.fixtureDirect = []; });
    await page.locator('#btnNewDownload').click();
    assert(await page.locator('.dl-new-dialog').isVisible());
    await page.locator('#ndUrls').fill('https://example.com/a.zip\nhttps://example.com/b.pdf');
    await page.locator('#ndDest').fill('D:/Downloads/Test');
    await page.locator('#ndFilename').fill('ignored.zip');
    await page.locator('.dl-advanced summary').click();
    await page.locator('#ndReferer').fill('https://example.com/page');
    await page.locator('#ndCookie').fill('sid=1');
    await page.locator('#ndSpeed').fill('512');
    await page.locator('#ndStart').click();
    await page.waitForFunction(() => window.fixtureDirect.length === 1);
    let call = await page.evaluate(() => window.fixtureDirect[0]);
    assert.deepEqual(call.urls, ['https://example.com/a.zip', 'https://example.com/b.pdf']);
    assert.equal(call.options.dest_dir, 'D:/Downloads/Test');
    assert.equal(call.options.referer, 'https://example.com/page');
    assert.equal(call.options.cookie, 'sid=1');
    assert.equal(call.options.speed_limit_kb, 512);
    assert.equal(call.options.filename, undefined, '多链接时不应用单文件重命名');
    await page.waitForFunction(() => !document.querySelector('.dl-new-dialog'));
    ok('提交成功后关闭对话框');
    ok('新建下载：多链接、保存目录、Referer/Cookie 与限速提交');

    // 2. 单链接可指定文件名
    await page.evaluate(() => { switchPage('download'); window.fixtureDirect = []; });
    await page.locator('#btnNewDownload').click();
    await page.locator('#ndUrls').fill('https://example.com/one.bin');
    await page.locator('#ndFilename').fill('custom.bin');
    await page.locator('#ndStart').click();
    await page.waitForFunction(() => window.fixtureDirect.length === 1);
    call = await page.evaluate(() => window.fixtureDirect[0]);
    assert.equal(call.options.filename, 'custom.bin');
    ok('新建下载：单链接可指定保存文件名');

    // 3. 批量下载页自动识别任意 HTTP(S) 直链，不走 Civitai 解析
    await page.evaluate(() => { switchPage('download'); window.fixtureDirect = []; window.fixtureCalls = []; });
    await page.locator('#urlRows .url-row input').first().fill('https://example.com/direct.bin');
    await page.locator('#btnParse').click();
    await page.waitForFunction(() => window.fixtureDirect.length === 1);
    assert.equal(await page.evaluate(() => window.fixtureCalls.some((c) => c.method === 'parse_urls')), false);
    call = await page.evaluate(() => window.fixtureDirect[0]);
    assert.deepEqual(call.urls, ['https://example.com/direct.bin']);
    ok('批量下载页：任意 HTTP(S) 链接自动走直链下载');

    // 4. 抓取页面链接：筛选结果、勾选后批量加入
    await page.evaluate(() => {
      switchPage('download'); window.fixtureDirect = [];
      window.fixtureGrab = [
        { url: 'https://example.com/v.mp4', filename: 'v.mp4', category: 'Video' },
        { url: 'https://example.com/d.pdf', filename: 'd.pdf', category: 'Documents' },
      ];
    });
    await page.locator('#btnGrabLinks').click();
    await page.locator('#glUrl').fill('https://example.com/downloads');
    await page.locator('#glFetch').click();
    await page.waitForFunction(() => document.querySelectorAll('#glList .dl-grab-row').length === 2);
    assert((await page.locator('#glList').innerText()).includes('v.mp4'));
    await page.locator('#glNone').click();
    await page.locator('#glList .gl-cb').first().check();
    await page.locator('#glDownload').click();
    await page.waitForFunction(() => window.fixtureDirect.length === 1);
    call = await page.evaluate(() => window.fixtureDirect[0]);
    assert.deepEqual(call.urls, ['https://example.com/v.mp4']);
    ok('抓取页面链接：列出候选、按勾选批量加入');

    // 5. 剪贴板监控：开关、提示条、下载与忽略
    await page.evaluate(() => {
      switchPage('download'); window.fixtureDirect = []; window.fixtureDismissed = [];
      window.fixtureClipboard = { enabled: true, urls: ['https://example.com/clip.zip'] };
    });
    await page.locator('#btnClipboardWatch').click();
    await page.waitForFunction(() => window.fixtureCalls.some((c) => c.method === 'save_config' && c.args[0].clipboard_monitor_enabled === true));
    assert.equal(await page.locator('#btnClipboardWatch').getAttribute('aria-pressed'), 'true');
    await page.evaluate(() => clipboardWatchTick());
    await page.waitForFunction(() => !!document.getElementById('dlClipToast'));
    assert((await page.locator('#dlClipToast').innerText()).includes('clip.zip'));
    await page.locator('#dlClipDownload').click();
    await page.waitForFunction(() => window.fixtureDirect.length === 1);
    call = await page.evaluate(() => window.fixtureDirect[0]);
    assert.deepEqual(call.urls, ['https://example.com/clip.zip']);
    await page.evaluate(() => showClipboardToast(['https://example.com/ignore.zip']));
    await page.locator('#dlClipIgnore').click();
    await page.waitForFunction(() => window.fixtureDismissed.length === 1);
    assert.deepEqual(await page.evaluate(() => window.fixtureDismissed[0]), ['https://example.com/ignore.zip']);
    ok('剪贴板监控：开关持久化、提示条下载与忽略');

    // 6. 完成后动作：确认、倒计时状态、取消
    await page.evaluate(() => { switchPage('dlmanager'); window.fixtureCalls = []; window.fixturePower = { ok: true, action: 'none', countdown_s: 0, fired: false, message: '' }; });
    await page.locator('#dlPowerAction').selectOption('shutdown');
    await page.locator('#cfOk').click();
    await page.waitForFunction(() => window.fixtureCalls.some((c) => c.method === 'set_power_action' && c.args[0] === 'shutdown'));
    await page.evaluate(() => { window.fixturePower = { ok: true, action: 'shutdown', countdown_s: 12, fired: false, message: '' }; });
    await page.evaluate(() => pollPowerState());
    await page.waitForFunction(() => !document.getElementById('dlPowerStatus').hidden);
    assert((await page.locator('#dlPowerStatus').innerText()).includes('12'));
    assert(await page.locator('#dlPowerCancel').isVisible());
    await page.locator('#dlPowerCancel').click();
    await page.waitForFunction(() => window.fixtureCalls.some((c) => c.method === 'cancel_power_action'));
    await page.waitForFunction(() => document.getElementById('dlPowerCancel').hidden);
    ok('完成后动作：确认设置、倒计时显示与取消');

    // 7. 速度曲线、来源标签与右键单任务限速
    await page.evaluate(() => {
      switchPage('dlmanager');
      window.fixtureSpeed = [];
      window.fixtureTasks = [{ id: 'dl-1', filename: 'movie.mp4', status: 'downloading', progress: 50,
        downloaded: 50, total: 100, speed: 1048576, source: 'direct', speed_limit_kb: 0, dest_dir: 'D:/Downloads/Video' }];
    });
    await page.evaluate(() => dlRefresh(true));
    await page.evaluate(() => {
      state.dlSpeedHistory.clear();
      state.dlSpeedHistory.set('dl-1', [{ t: 1, v: 1048576 }, { t: 2, v: 2097152 }]);
    });
    await page.evaluate(() => dlRefresh(true));
    await page.waitForFunction(() => !!document.querySelector('#dlTable tr[data-task-id="dl-1"] .dl-spark'));
    assert((await page.locator('#dlTable tr[data-task-id="dl-1"]').innerText()).includes('直链'));
    await page.locator('#dlTable tr[data-task-id="dl-1"] .c-file').click({ button: 'right' });
    await page.waitForFunction(() => document.getElementById('ctxMenu').style.display === 'block');
    await page.locator('#ctxMenu [data-act="dl_limit"]').click();
    await page.waitForFunction(() => !!document.getElementById('slValue'));
    await page.locator('#slValue').fill('256');
    await page.locator('#slOk').click();
    await page.waitForFunction(() => window.fixtureSpeed.length === 1);
    assert.deepEqual(await page.evaluate(() => window.fixtureSpeed[0]), ['dl-1', 256]);
    ok('下载任务：来源标签、速度曲线与右键单任务限速');

    // 8. 导入/导出链接
    await page.evaluate(() => { switchPage('download'); window.fixtureDirect = []; });
    await page.locator('#urlRows').evaluate((e) => { e.innerHTML = ''; });
    await page.evaluate(() => addUrlRow());
    const tmp = path.join(root, 'tests', '.tmp-direct-links.txt');
    fs.writeFileSync(tmp, 'https://example.com/import1.bin\nhttps://example.com/import2.bin\n', 'utf8');
    try {
      await page.locator('#dlImportFile').setInputFiles(tmp);
      await page.waitForFunction(() => document.querySelectorAll('#urlRows .url-row input').length === 2);
      assert.equal(await page.locator('#urlRows .url-row input').first().inputValue(), 'https://example.com/import1.bin');
    } finally {
      fs.rmSync(tmp, { force: true });
    }
    await page.evaluate(() => {
      window.fixtureTasks = [{ id: 'exp-1', filename: 'a.bin', url: 'https://example.com/export.bin', status: 'done' }];
      switchPage('dlmanager');
    });
    const downloadPromise = page.waitForEvent('download');
    await page.locator('#dlExportList').click();
    const download = await downloadPromise;
    assert.match(download.suggestedFilename(), /^cft-download-list-\d{8}-\d{4}\.txt$/);
    const exported = fs.readFileSync(await download.path(), 'utf8');
    assert.equal(exported.trim(), 'https://example.com/export.bin');
    ok('导入/导出链接：文本文件导入与任务链接导出');

    assert.equal(errors.length, 0, errors.join('\n'));
    ok('新界面无前端异常');
    console.log('PASSED ' + passed);
  } finally {
    await browser.close();
    await new Promise((r) => server.close(r));
  }
})().catch((e) => { console.error(e); process.exitCode = 1; });
