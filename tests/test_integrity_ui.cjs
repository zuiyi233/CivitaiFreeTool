/* 内容索引/完整性面板的真实浏览器回归：假桥、无网络、无真实文件操作。 */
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
      window.__intStarts = [];
      window.__intPause = 0;
      window.__intStatus = 0;
      window.__intReport = [];
      window.__intRunning = false;
      window.__intWasPaused = false;
      window.__intPoll = 0;
      window.__rmCalls = [];
      window.__depDownloads = [];
      window.__opened = [];
      window.__planCalls = 0;
      window.__cleanupPaths = [];
      window.__partRecycle = [];
      window.__planConfirm = false;
      window.__conflictCalls = 0;
      window.__archivePlan = null;
      window.CftModelArchive = { openPlan: (paths) => { window.__archivePlan = paths; } };
      window.confirmBox = async () => window.__planConfirm;
      const cp = { exists: true, sha_state: "known" };
      window.__conflicts = {
        ok: true, library_ready: true,
        totals: { groups: 3, invalid: 0, conflict: 2, duplicate: 1,
                  files: 6, known_hashes: 4, unknown_hashes: 2 },
        truncated: { groups: false, paths: false },
        warnings: ["测试夹具：同名冲突"],
        groups: [
          { kind: "basename", key: "same", label: "same.safetensors",
            severity: "duplicate", hash_state: "same", count: 2, bytes: 2048,
            paths_truncated: false, paths: [
              Object.assign({}, cp, { path: "D:/models/a/same.safetensors", name: "same.safetensors",
                                      size: 1024, rel: "a/same.safetensors", root: "D:/models/a",
                                      sha256: "a".repeat(64) }),
              Object.assign({}, cp, { path: "E:/models/b/same.safetensors", name: "same.safetensors",
                                      size: 1024, rel: "b/same.safetensors", root: "E:/models/b",
                                      sha256: "a".repeat(64) }),
            ] },
          { kind: "relpath", key: "loras/x", label: "loras/x.safetensors",
            severity: "conflict", hash_state: "different", count: 2, bytes: 4096,
            paths_truncated: false, paths: [
              Object.assign({}, cp, { path: "D:/models/loras/x.safetensors",
                                      name: "x.safetensors", size: 2048, rel: "loras/x.safetensors",
                                      root: "D:/models", sha256: "b".repeat(64) }),
              Object.assign({}, cp, { path: "E:/models/loras/x.safetensors",
                                      name: "x.safetensors", size: 2048, rel: "loras/x.safetensors",
                                      root: "E:/models", sha256: "c".repeat(64) }),
            ] },
          { kind: "model-version", key: "1|2", label: "model 1 / version 2",
            severity: "conflict", hash_state: "unknown", count: 2, bytes: 512,
            paths_truncated: false, paths: [
              Object.assign({}, cp, { path: "D:/models/a/v2.safetensors", name: "v2.safetensors",
                                      size: 256, rel: "a/v2.safetensors", root: "D:/models/a",
                                      sha256: "", sha_state: "unknown" }),
              Object.assign({}, cp, { path: "D:/models/b/v2.safetensors", name: "v2.safetensors",
                                      size: 256, rel: "b/v2.safetensors", root: "D:/models/b",
                                      sha256: "", sha_state: "unknown" }),
            ] },
        ],
      };
      window.__plan = {
        ok: true, checked_at: 1760000100,
        coverage: { models: 5, indexed: 4, stale: 1, missing: 0, percent: 80 },
        totals: { duplicates: 1, duplicate_files: 1, waste_bytes: 100,
                  conflicts: 1, orphans: 2, orphan_bytes: 50, parts: 1 },
        duplicates: [{ sha256: "d".repeat(64), size: 100,
                       suggest_keep: "D:/models/keep.safetensors",
                       keep_name: "keep.safetensors", keep_dir: "D:/models",
                       dups: [{ path: "D:/models/dup.safetensors", name: "dup.safetensors",
                                dir: "D:/models", size: 100 }] }],
        conflicts: [{ name: "clash.safetensors", size: 10, items: [
          { path: "D:/models/a/clash.safetensors", sha256: "e".repeat(64) },
          { path: "D:/models/b/clash.safetensors", sha256: "f".repeat(64) },
        ] }],
        orphans: [
          { path: "D:/models/gone.civitai.info", name: "gone.civitai.info",
            kind: "sidecar", suffix: ".civitai.info", size: 50 },
          { path: "D:/models/old.safetensors.part", name: "old.safetensors.part",
            kind: "part", suffix: ".part", size: 20, base_exists: false },
        ],
        warnings: ["测试夹具：清理计划"],
      };
      const itemBase = { size: 1048576, index: { status: "indexed", sha256: "a".repeat(64), at: 1 },
                         header: { status: "ok" }, hash: { status: "match" },
                         pickle: { status: "skipped" }, sidecar: { status: "claims", model_id: "7",
                         version_id: "99", file_id: "3", expected: ["a".repeat(64)] }, actions: [] };
      const report = {
        ok: true, checked_at: 1760000000,
        summary: { total: 4, ok: 1, warn: 1, bad: 1, unknown: 1 },
        items: [
          Object.assign({}, itemBase, {
            path: "D:/models/bad.safetensors", name: "bad.safetensors", verdict: "bad",
            header: { status: "bad", issues: ["张量越界"] }, hash: { status: "mismatch",
            actual: "b".repeat(64), expected: ["c".repeat(64)] },
            issues: [{ severity: "bad", code: "safetensors_header", msg: "张量数据越过文件末尾" }],
          }),
          Object.assign({}, itemBase, {
            path: "D:/models/missing.safetensors", name: "missing.safetensors", verdict: "warn",
            index: { status: "missing", sha256: "", at: 0 }, hash: { status: "unknown" },
            sidecar: { status: "missing", model_id: "", version_id: "", expected: [] },
            issues: [{ severity: "unknown", code: "hash_unverified", msg: "尚未计算内容哈希" },
                     { severity: "warn", code: "sidecar", msg: "没有侧车文件" }],
          }),
          Object.assign({}, itemBase, {
            path: "D:/models/unknown.safetensors", name: "unknown.safetensors", verdict: "unknown",
            index: { status: "stale", sha256: "", at: 1 }, hash: { status: "unknown" },
            sidecar: { status: "claims", model_id: "8", version_id: "", expected: [] },
            issues: [{ severity: "unknown", code: "hash_unverified", msg: "索引已过期，无法核对" }],
          }),
          Object.assign({}, itemBase, {
            path: "D:/models/good.safetensors", name: "good.safetensors", verdict: "ok",
            issues: [],
          }),
        ],
        orphan_parts: [{ path: "D:/models/old.safetensors.part", size: 123, mtime: 1,
                         base_exists: false }],
        warnings: ["测试夹具：未联网"], rejected: [], truncated: false,
      };
      const status = {
        running: false, paused: false, total: 4, done: 4, hashed: 4, skipped: 0, reused: 0,
        errors: [{ path: "D:/models/broken.safetensors", msg: "哈希读取失败" }],
        coverage: { models: 5, indexed: 4, stale: 1, missing: 1, percent: 80, entries: 4 },
        index: { path: "D:/app/model_hash_index.json", exists: true, entries: 4,
                 updated_at: 1760000000, roots: ["D:/models"] },
        at: 1760000000, msg: "索引完成：4 个文件", warnings: [], roots: ["D:/models"],
        current: "", rejected: [], truncated: false,
      };
      const original = api.call.bind(api);
      api.call = async (method, ...args) => {
        if (method === 'hash_index_status') {
          window.__intStatus++;
          if (window.__intRunning) {
            window.__intPoll++;
            if (window.__intPoll >= 2) window.__intRunning = false;
          }
          return Object.assign({}, status, window.__intRunning
            ? { running: true, done: 2, msg: "正在索引" }
            : { running: false, paused: window.__intWasPaused,
                msg: window.__intWasPaused ? "已暂停：已处理 1/4" : status.msg });
        }
        if (method === 'hash_index_start') {
          window.__intStarts.push(args);
          window.__intRunning = true;
          window.__intWasPaused = false;
          window.__intPoll = 0;
          return { ok: true, started: true, running: true, total: 4 };
        }
        if (method === 'hash_index_pause') {
          window.__intPause++;
          window.__intRunning = false;
          window.__intWasPaused = true;
          return { ok: true, paused: true, msg: "已请求暂停" };
        }
        if (method === 'model_integrity_report') {
          window.__intReport.push(args);
          if (args[0]) {
            const path = String(args[0][0] || "");
            const item = report.items.find((x) => x.path === path);
            const summary = { total: item ? 1 : 0, ok: 0, warn: 0, bad: 0, unknown: 0 };
            if (item) summary[item.verdict] = 1;
            return Object.assign({}, report, { items: item ? [item] : [], summary,
              orphan_parts: report.orphan_parts.filter((p) => p.path === path) });
          }
          return report;
        }
        if (method === 'library_cleanup_plan') {
          window.__planCalls++;
          return JSON.stringify(window.__plan);
        }
        if (method === 'model_conflicts') {
          window.__conflictCalls++;
          return JSON.stringify(window.__conflicts);
        }
        if (method === 'mm_dedupe_delete') {
          window.__cleanupPaths.push(args[0]);
          return { ok: true, started: true, total: (args[0] || []).length, msg: "开始清理" };
        }
        if (method === 'recycle_orphan_parts') {
          window.__partRecycle.push(args[0]);
          return { ok: true, started: true, total: (args[0] || []).length, msg: "开始清理 1 个文件" };
        }
        if (method === 'get_mm_progress') {
          return { running: false, msg: "已移入回收站 3/3 个" };
        }
        if (method === 'rm_file') {
          window.__rmCalls.push(args[0]);
          return { ok: true, msg: "已移入回收站" };
        }
        if (method === 'download_model_dependencies') {
          window.__depDownloads.push(args[0]);
          return JSON.stringify({ ok: true, items: [{ ok: true, msg: "已加入队列" }] });
        }
        if (method === 'open_in_folder' || method === 'open_folder_location') {
          window.__opened.push([method, args[0]]);
          return { ok: true };
        }
        return original(method, ...args);
      };
    });

    // 1) 资源库工具栏入口 + 覆盖率/错误展示
    await page.evaluate(() => document.querySelector('#libIntegrityBtn').click());
    await page.locator('.int-dialog').waitFor();
    await page.waitForFunction(() => window.__intStatus >= 1);
    assert((await page.locator('.int-dialog').innerText()).includes('覆盖率 80%'));
    assert((await page.locator('.int-dialog').innerText()).includes('已索引 4 / 5'));
    assert((await page.locator('.int-dialog').innerText()).includes('错误 1 条'));
    ok('资源库「内容索引」入口显示覆盖率、进度与错误');

    // 2) 开始/刷新：显式调用，不自动体检
    await page.locator('.int-start').click();
    await page.waitForFunction(() => window.__intStarts.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__intStarts[0]), [null, false]);
    await page.waitForFunction(() => document.querySelector('.int-progress'));
    assert((await page.locator('.int-dialog').innerText()).includes('内容索引已开始'));
    await page.waitForFunction(() => !document.querySelector('.int-progress'), null, { timeout: 5000 });
    assert.equal(await page.evaluate(() => window.__intReport.length), 0);
    ok('开始索引按全库范围启动，进度可见且不自动体检');

    // 3) 暂停：确认调用且状态如实回落
    await page.locator('.int-start').click();
    await page.waitForFunction(() => window.__intStarts.length === 2);
    await page.locator('.int-pause').click();
    await page.waitForFunction(() => window.__intPause === 1);
    await page.waitForFunction(() => document.querySelector('.int-dialog')?.innerText.includes('已请求暂停'));
    assert((await page.locator('.int-dialog').innerText()).includes('已暂停'));
    ok('暂停按钮请求后端并显示暂停状态');

    // 4) 全库体检：按严重度分组，unknown 明确写“不代表安全”
    await page.locator('.int-report').click();
    await page.waitForFunction(() => document.querySelectorAll('.int-card').length === 5);
    const text = await page.locator('.int-dialog').innerText();
    assert(text.includes('损坏 / 异常 1'));
    assert(text.includes('警告 1'));
    assert(text.includes('未知（不代表安全） 1'));
    assert(text.includes('孤儿 .part 文件 1'));
    assert.equal(await page.locator('.int-card.int-ok').count(), 1);
    assert.equal(await page.locator('.int-card.int-unknown [data-int-act="redownload"]').count(), 0);
    ok('体检结果按严重度分组，未知文件未提供猜测式重下');

    // 5) 重新下载：先确认，确认前零动作；确认后按精确 file_id 入队
    const badCard = page.locator('.int-card', { hasText: 'bad.safetensors' });
    await badCard.locator('[data-int-act="redownload"]').click();
    await badCard.locator('.int-confirm').waitFor();
    assert.equal(await page.evaluate(() => window.__rmCalls.length), 0);
    assert.equal(await page.evaluate(() => window.__depDownloads.length), 0);
    await badCard.locator('.int-yes').click();
    await page.waitForFunction(() => window.__depDownloads.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__depDownloads[0]),
      [{ model_id: '7', version_id: '99', file_ids: ['3'] }]);
    assert.equal(await page.evaluate(() => window.__rmCalls.length), 1);
    ok('重新下载二次确认后才回收并按侧车 file_id 重新入队');

    // 6) 回收站：取消不发动作，确认才调用
    const warnCard = page.locator('.int-card', { hasText: 'missing.safetensors' });
    await warnCard.locator('[data-int-act="recycle"]').click();
    await warnCard.locator('.int-no').click();
    assert.equal(await page.evaluate(() => window.__rmCalls.length), 1);
    await warnCard.locator('[data-int-act="recycle"]').click();
    await warnCard.locator('.int-yes').click();
    await page.waitForFunction(() => window.__rmCalls.length === 2);
    assert.equal(await page.evaluate(() => window.__rmCalls[1]), 'D:/models/missing.safetensors');
    ok('移入回收站取消为零动作，确认后才调用');

    // 6a) 孤儿 .part：取消零动作，确认后走专用接口，不误用 rm_file
    const partCard = page.locator('.int-card', { hasText: 'old.safetensors.part' });
    await partCard.locator('[data-int-act="recycle"]').click();
    await partCard.locator('.int-confirm').waitFor();
    assert((await partCard.innerText()).includes('清理这个未完成的 .part'));
    await partCard.locator('.int-no').click();
    assert.equal(await page.evaluate(() => window.__partRecycle.length), 0);
    await partCard.locator('[data-int-act="recycle"]').click();
    await partCard.locator('.int-yes').click();
    await page.waitForFunction(() => window.__partRecycle.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__partRecycle[0]),
      ['D:/models/old.safetensors.part']);
    assert.equal(await page.evaluate(() => window.__rmCalls.length), 2);
    await page.waitForFunction(() =>
      document.querySelector('.int-dialog')?.innerText.includes('临时文件已移入回收站'));
    ok('孤儿 .part 取消零动作，确认后走专用接口且不误删成品侧车');

    // 6b) 清理计划：只读生成、默认不勾选、取消零动作、确认后只回收勾选路径
    await page.locator('.int-plan-open').click();
    await page.waitForFunction(() => window.__planCalls === 1);
    await page.locator('.int-plan .int-plan-head').waitFor();
    const planText = await page.locator('.int-plan').innerText();
    assert(planText.includes('完全相同的文件 1 组'));
    assert(planText.includes('同名同体积但内容不同 1 组'));
    assert(planText.includes('孤儿文件 2 个'));
    assert(planText.includes('测试夹具：清理计划'));
    assert.equal(await page.locator('input[data-plan-path]:checked').count(), 0);
    assert.equal(await page.locator('.int-plan-apply').isDisabled(), true);
    await page.locator('.int-plan-apply').click({ force: true });
    assert.equal(await page.evaluate(() => window.__cleanupPaths.length), 0);
    await page.evaluate(() => { window.__planConfirm = true; });
    await page.locator('.int-plan-all').click();
    assert.equal(await page.locator('input[data-plan-path]:checked').count(), 3);
    assert((await page.locator('.int-plan-apply').innerText()).includes('3'));
    await page.locator('.int-plan-apply').click();
    await page.waitForFunction(() => window.__cleanupPaths.length === 1);
    const cleaned = await page.evaluate(() => window.__cleanupPaths[0]);
    assert.deepEqual(cleaned.sort(), [
      'D:/models/dup.safetensors', 'D:/models/gone.civitai.info',
      'D:/models/old.safetensors.part',
    ].sort());
    await page.waitForFunction(() =>
      document.querySelector('.int-dialog')?.innerText.includes('已移入回收站 3/3 个'));
    ok('清理计划默认不勾选；取消零动作，确认后只回收勾选路径');

    // 6c) 同名冲突页签：只读分组、严重度/哈希状态与跳转
    await page.locator('.int-view-conflicts').click();
    await page.waitForFunction(() => window.__conflictCalls === 1);
    await page.locator('.int-conflict').waitFor();
    const conflictText = await page.locator('.int-dialog').innerText();
    assert(conflictText.includes('跨目录同名 1'));
    assert(conflictText.includes('完全重复 1') && conflictText.includes('冲突 2'));
    assert(conflictText.includes('SHA 全部一致') && conflictText.includes('SHA 不同'));
    assert(conflictText.includes('SHA 未知'));
    assert(conflictText.includes('D:/models/a/same.safetensors'));
    assert(conflictText.includes('model 1 / version 2'));
    assert(conflictText.includes('测试夹具：同名冲突'));
    ok('同名冲突页签按三种视角展示严重度、路径与哈希状态');

    const planCallsBefore = await page.evaluate(() => window.__planCalls);
    await page.locator('.int-conflict-plan').first().click();
    await page.waitForFunction((n) => window.__planCalls === n, planCallsBefore + 1);
    await page.locator('.int-plan .int-plan-head').waitFor();
    assert.equal(await page.locator('.int-conflict').count(), 0);
    ok('冲突组可直接跳到清理计划');

    await page.locator('.int-view-conflicts').click();
    await page.locator('.int-conflict').waitFor();
    assert.equal(await page.evaluate(() => window.__conflictCalls), 1);   // 已缓存不重复请求
    await page.locator('.int-conflict-archive').first().click();
    await page.waitForFunction(() => Array.isArray(window.__archivePlan));
    assert.deepEqual(await page.evaluate(() => window.__archivePlan),
      ['D:/models/a/same.safetensors', 'E:/models/b/same.safetensors']);
    await page.locator('.int-dialog').waitFor({ state: 'detached' });
    ok('冲突组可带路径打开归档计划');

    await page.evaluate(() => CftIntegrity.openIndex());
    await page.locator('.int-dialog').waitFor();

    // 7) AI 安全关闭：关闭面板不补确认、不再下载
    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.int-dialog').waitFor({ state: 'detached' });
    assert.equal(await page.evaluate(() => window.__depDownloads.length), 1);
    ok('完整性面板登记为可安全关闭，关闭不触发任何动作');

    // 8) 模型详情内联完整性块 + 完整面板入口
    await page.locator('.nav-tab[data-page="models"]').click();
    await page.waitForFunction(() => document.querySelector('#page-models').classList.contains('active'));
    await page.evaluate(() => showModelDetail('D:/models/bad.safetensors'));
    await page.waitForFunction(() => document.querySelector('#dIntegrityBody .int-inline-head'));
    const inline = await page.locator('#dIntegrityBody').innerText();
    assert(inline.includes('损坏 / 异常'));
    assert(inline.includes('不一致'));
    await page.locator('#dIntegrityBody [data-int-inline="dialog"]').click();
    await page.locator('.int-dialog').waitFor();
    assert((await page.locator('.int-dialog').innerText()).includes('bad.safetensors'));
    ok('模型详情内联显示完整性结论，并可打开同一面板');

    await page.evaluate(() => { CftIntegrity.close(); closeDetail(); });
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' integrity UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
