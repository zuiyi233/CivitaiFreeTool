/* 数据与备份面板：恢复点设置、创建确认、轮换列表与预览、资源库缺失修复；假桥零写盘。 */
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
      window.__settingsCalls = [];
      window.__createCalls = [];
      window.__previewCalls = [];
      window.__storageCalls = 0;
      window.__cacheCalls = 0;
      window.__recycleCalls = [];
      window.__archiveSettingsCalls = [];
      window.__archiveRestoreCalls = [];
      window.__healthCalls = [];
      window.__healthItemOk = {
        name: 'CFT-recovery-20261027-120000.zip', kind: 'recovery', size: 2048,
        mtime: 1793006400, structure: { ok: true }, deep: { status: 'skipped' },
        restorable: true, warnings: [],
      };
      window.__healthItemBad = {
        name: 'CFT-state-backup-20261027-110000.zip', kind: 'state-backup', size: 1024,
        mtime: 1793002800, structure: { ok: true }, deep: { status: 'skipped' },
        restorable: false, warnings: ['清单条目缺失：user_config.json'],
      };
      window.__healthFixture = {
        ok: true, deep: false, generated_at: 1793006400,
        summary: { total: 2, restorable: 1, unrestorable: 1, unknown: 0,
                   deep_checked: 0, deep_failed: 0, state_files: 3, recoverable: 1 },
        items: [window.__healthItemOk, window.__healthItemBad],
        state_files: [{ name: 'user_config.json', recoverable: true }],
        warnings: ['CFT-state-backup-20261027-110000.zip：清单条目缺失'],
      };
      window.__healthDeep = {
        ok: true, deep: true, generated_at: 1793006500,
        summary: { total: 2, restorable: 1, unrestorable: 1, unknown: 0,
                   deep_checked: 1, deep_failed: 1, state_files: 3, recoverable: 1 },
        items: [window.__healthItemOk,
                Object.assign({}, window.__healthItemBad,
                  { deep: { status: 'failed' }, warnings: ['哈希不一致：user_config.json'] })],
        state_files: [{ name: 'user_config.json', recoverable: true }],
        warnings: [],
      };
      window.__archiveState = {
        ok: true, archive_dir: '',
        archive: { dir: '', valid: false, reason: '尚未设置归档目录' },
        manifest_path: 'C:/app/data/model_archive.json',
        items: [], totals: { count: 0, bytes: 0, restorable: 0 },
        unsupported: false, warnings: [],
      };
      window.__posterPath = 'C:/app/data/media_posters/deadbeef.jpg';
      window.__imagesPath = 'D:/out/b.images';
      window.__cachePlan = {
        ok: true, checked_at: 1793006400, poster_dir: 'C:/app/data/media_posters',
        roots: ['D:/out'],
        orphans: {
          posters: [{ name: 'deadbeef.jpg', path: window.__posterPath, size: 6 }],
          images: [{ name: 'b.images', path: window.__imagesPath, size: 1, files: 1, truncated: false }],
        },
        retained_missing: [{ name: 'keep.jpg', path: 'C:/app/data/media_posters/keep.jpg' }],
        totals: { posters: 1, poster_bytes: 6, images: 1, image_bytes: 1, bytes: 7, count: 2 },
        coverage: { poster_scanned: 3, dirs_scanned: 4, truncated: false },
        warnings: [],
      };
      window.__dbCalls = { health: [], vacuum: [] };
      window.__dbHealth = {
        ok: true, exists: true, path: 'C:/app/data/media_library.db',
        size_bytes: 2 * 1024 * 1024, wal_bytes: 0, total_bytes: 2 * 1024 * 1024,
        page_size: 4096, page_count: 512, freelist_count: 64,
        reclaimable_bytes: 64 * 4096, journal_mode: 'wal',
        quick_check: 'ok', quick_messages: [], integrity: 'unknown', deep: false,
        deep_timed_out: false,
        snapshot: { path: 'C:/app/data/media_library.db.pre-vacuum-20261027-120000.bak',
                    size: 1024, mtime: 1793006400 },
        checked_at: 1793006400,
      };
      window.__dbDeep = Object.assign({}, window.__dbHealth, { deep: true, integrity: 'ok' });
      window.__locationCalls = 0;
      window.__locations = {
        ok: true, generated_at: 1793006400,
        items: [
          { key: 'models-0', group: 'models', group_label: '模型目录', label: '模型目录 1',
            path: 'D:/models', exists: true, is_dir: true, writable: true, reparse: false,
            free_bytes: 100 * 1024 * 1024, total_bytes: 1024 * 1024 * 1024,
            used_ratio: 0.9, volume: 'D:', warnings: [] },
          { key: 'media-0', group: 'media', group_label: '媒体目录', label: '媒体根 1',
            path: 'E:/out', exists: true, is_dir: true, writable: false, reparse: false,
            free_bytes: null, total_bytes: null, used_ratio: null, volume: 'E:',
            warnings: ['目录只读或不可写', '无法读取剩余空间（unknown）'] },
        ],
        groups: [{ group: 'models', label: '模型目录', count: 1 },
                 { group: 'media', label: '媒体目录', count: 1 }],
        duplicate_paths: [{ path: 'D:/models', path_keys: ['models-0', 'comfyui-models'] }],
        same_volume: [{ volume: 'D:', path_keys: ['models-0', 'comfyui-models'] }],
        unconfigured: ['恢复点目录'],
        warnings: ['有 1 组配置指向同一目录（重复路径）'],
      };
      window.__missingCalls = { plan: 0, relink: [], purge: [] };
      window.__missingPlan = {
        ok: true, total: 3, shown: 3, limit: 500, truncated: false,
        stats: { relinkable: 1, ambiguous: 1, none: 1 },
        items: [
          { id: 11, path: 'D:/out/a.png', relpath: 'a.png', kind: 'image', size: 7,
            missing_since: 1793000000, starred: true, tags: [{ id: 1, name: 'tag' }],
            status: 'relinkable', candidate: { id: 21, path: 'E:/out/a.png' },
            candidates: [{ id: 21, path: 'E:/out/a.png' }] },
          { id: 12, path: 'D:/out/b.png', relpath: 'b.png', kind: 'image', size: 9,
            missing_since: 1793000000, starred: false, tags: [],
            status: 'ambiguous', candidate: null,
            candidates: [{ id: 22, path: 'E:/out/b.png' }, { id: 23, path: 'F:/out/b.png' }] },
          { id: 13, path: 'D:/out/c.png', relpath: 'c.png', kind: 'image', size: 5,
            missing_since: 1793000000, starred: false, tags: [],
            status: 'none', candidate: null, candidates: [] },
        ],
        warnings: [],
      };
      window.__confirm = false;
      window.confirmBox = async () => window.__confirm;
      window.__copied = '';
      window.__copyText = async (text) => { window.__copied = String(text || ''); return true; };
      window.__storageFixture = {
        ok: true, generated_at: 1793006400,
        totals: { bytes: 10240, models: 4096, media: 2048, caches: 1024, state: 512, backups: 2560 },
        sections: {
          models: { scanned: true, count: 2, bytes: 4096,
                    by_type: [{ type: "Checkpoint", bytes: 4096 }], by_root: [] },
          media: { available: true, count: 3, bytes: 2048, kinds: [],
                   missing: { count: 1, bytes: 0 }, roots: [] },
          caches: { bytes: 1024, items: [{ label: "媒体海报缓存", path: "D:/app/media_posters",
                                           bytes: 1024, truncated: false }] },
          state: { bytes: 512, files: 2, items: [] },
          backups: { bytes: 2560, count: 2, items: [] },
        },
        largest: [{ name: "big.safetensors", path: "D:/models/big.safetensors",
                    kind: "model", size: 4096 }],
        unused: { available: true, count: 1, bytes: 500, reliable: true, notes: [] },
        warnings: ["测试夹具：存储报告"],
      };
      window.__point = {
        name: 'CFT-recovery-20261026-120000.zip',
        path: 'D:/rec/CFT-recovery-20261026-120000.zip',
        size: 2048, mtime: 1793006400,
      };
      window.__points = {
        ok: true,
        settings: { enabled: false, dir: '', keep: 5, interval_days: 7, last_at: 0 },
        points: { ok: true, dir: '', valid: false, reason: '尚未设置恢复点目录',
                  items: [], count: 0, total_size: 0, warnings: [] },
        plan: { ok: true, keep: 5, kept: [], remove: [], count: 0, remove_count: 0 },
        due: { due: false, enabled: false, dir: '', reason: '恢复点未开启',
               last_at: 0, interval_days: 7, next_at: 0 },
      };
      api.call = async (method, ...args) => {
        if (method === 'app_state_audit') return JSON.stringify({
          ok: true, summary: { ok: 1, missing: 0, invalid: 0, recoverable: 0, warnings: 0 },
          files: [], sqlite: { exists: false }, warnings: [],
        });
        if (method === 'app_state_recovery_points') return JSON.stringify(window.__points);
        if (method === 'storage_report') {
          window.__storageCalls++;
          return JSON.stringify(window.__storageFixture);
        }
        if (method === 'storage_locations') {
          window.__locationCalls++;
          return JSON.stringify(window.__locations);
        }
        if (method === 'lib_db_health') {
          window.__dbCalls.health.push(args[0]);
          return JSON.stringify(args[0] ? window.__dbDeep : window.__dbHealth);
        }
        if (method === 'lib_db_vacuum') {
          window.__dbCalls.vacuum.push(args[0]);
          if (!args[0]) {
            return JSON.stringify({
              ok: true, need_confirm: true, path: 'C:/app/data/media_library.db',
              size_bytes: 2 * 1024 * 1024, free_bytes: 10 * 1024 * 1024,
              reclaimable_bytes: 64 * 4096, snapshot_dir: 'C:/app/data',
              latest_snapshot: window.__dbHealth.snapshot, vacuumed: false,
              msg: '预览：压缩前会先在同目录创建快照，确认后才执行',
            });
          }
          window.__dbHealth = Object.assign({}, window.__dbHealth, {
            size_bytes: 1024 * 1024, page_count: 256, freelist_count: 0,
            reclaimable_bytes: 0,
          });
          return JSON.stringify({
            ok: true, vacuumed: true, before_bytes: 2 * 1024 * 1024,
            after_bytes: 1024 * 1024,
            snapshot: 'C:/app/data/media_library.db.pre-vacuum-20261027-130000.bak',
            quick_check: 'ok', msg: '压缩完成',
          });
        }
        if (method === 'backup_health') {
          window.__healthCalls.push(args[0]);
          return JSON.stringify(args[0] ? window.__healthDeep : window.__healthFixture);
        }
        if (method === 'model_archive_state') return JSON.stringify(window.__archiveState);
        if (method === 'model_archive_settings') {
          window.__archiveSettingsCalls.push(args[0]);
          const dir = args[0] || '';
          window.__archiveState = Object.assign({}, window.__archiveState, {
            archive_dir: dir,
            archive: { dir, valid: !!dir, reason: dir ? '' : '尚未设置归档目录' },
            items: dir ? [{
              name: 'a.safetensors', path: 'C:/models/a.safetensors',
              archived_path: 'D:/archive/models/a.safetensors', size: 100,
              archived_at: 1793006400, sha_state: 'unknown', restorable: true, reason: '',
            }] : [],
            totals: dir ? { count: 1, bytes: 100, restorable: 1 }
                        : { count: 0, bytes: 0, restorable: 0 },
          });
          return JSON.stringify(Object.assign({}, window.__archiveState,
            { msg: '归档目录已保存' }));
        }
        if (method === 'model_archive_restore') {
          window.__archiveRestoreCalls.push({ paths: args[0], confirm: args[1] });
          window.__archiveState = Object.assign({}, window.__archiveState, {
            items: [], totals: { count: 0, bytes: 0, restorable: 0 },
          });
          return JSON.stringify({ ok: true, count: 1, state: window.__archiveState,
                                  msg: '已恢复 1 个模型；重新扫描模型库后可见' });
        }
        if (method === 'media_cache_plan') {          window.__cacheCalls++;
          return JSON.stringify(window.__cachePlan);
        }
        if (method === 'media_cache_recycle') {
          window.__recycleCalls.push({ paths: args[0], confirm: args[1] });
          window.__cachePlan = Object.assign({}, window.__cachePlan, {
            orphans: { posters: [], images: [] }, retained_missing: [],
            totals: { posters: 0, poster_bytes: 0, images: 0, image_bytes: 0,
                      bytes: 0, count: 0 },
          });
          return JSON.stringify({ ok: true, removed: args[0], failed: [],
                                  msg: '已移入回收站 1 项' });
        }
        if (method === 'lib_missing_plan') {
          window.__missingCalls.plan++;
          return JSON.stringify(window.__missingPlan);
        }
        if (method === 'lib_missing_relink') {
          window.__missingCalls.relink.push({ ids: args[0], confirm: args[1] });
          return JSON.stringify({ ok: true, relinked: args[0].length, items: [], rejected: [],
                                  msg: '已重连 1 条缺失行（只改索引，未移动文件）' });
        }
        if (method === 'lib_missing_purge') {
          window.__missingCalls.purge.push({ ids: args[0], confirm: args[1] });
          return JSON.stringify({ ok: true, purged: args[0].length, items: [], rejected: [],
                                  msg: '已删除 1 条缺失索引行（文件与海报未改动）' });
        }
        if (method === 'app_state_recovery_settings') {
          window.__settingsCalls.push(args);
          const enabled = !!args[0], dir = args[1] || '';
          const keep = Number(args[2]) || 5, interval = Number(args[3]) || 7;
          window.__points = Object.assign({}, window.__points, {
            settings: { enabled, dir, keep, interval_days: interval, last_at: 0 },
            points: { ok: true, dir, valid: !!dir, reason: dir ? '' : '尚未设置恢复点目录',
                      items: [], count: 0, total_size: 0, warnings: [] },
            due: { due: false, enabled, dir, reason: dir ? '尚未创建过恢复点' : '恢复点未开启',
                   last_at: 0, interval_days: interval, next_at: 0 },
          });
          return JSON.stringify(window.__points);
        }
        if (method === 'app_state_recovery_create') {
          window.__createCalls.push(args);
          const items = [window.__point].concat(window.__points.points.items || []);
          window.__points = Object.assign({}, window.__points, {
            settings: Object.assign({}, window.__points.settings, { last_at: 1793006400 }),
            points: { ok: true, dir: 'D:/rec', valid: true, reason: '', items,
                      count: items.length, total_size: 4096, warnings: [] },
            plan: { ok: true, keep: window.__points.settings.keep, kept: items,
                    remove: [], count: items.length, remove_count: 0 },
          });
          return JSON.stringify({
            ok: true, name: window.__point.name, path: window.__point.path, size: 2048,
            redacted_keys: ['api_key'],
            rotation: { ok: true, kept: [], removed: ['D:/rec/old.zip'], failed: [],
                        msg: '已回收 1 个旧恢复点' },
            points: window.__points.points, warnings: [],
          });
        }
        if (method === 'app_state_restore_preview') {
          window.__previewCalls.push(args[0]);
          return JSON.stringify({
            ok: true, need_confirm: true,
            preview: { ok: true, zip: args[0],
                       files: [{ name: 'user_config.json', label: '设置', kind: 'json',
                                 size: 100, current_exists: true, current_size: 90 }],
                       redacted_keys: ['api_key'], warnings: [] },
          });
        }
        if (method === 'diagnostics_support_files') return JSON.stringify({
          ok: true, items: [{ name: 'CFT-support-20261027-120000.zip',
            path: 'D:/app/CFT-support-20261027-120000.zip', bytes: 2048,
            at: 1793006400 }] });
        if (method === 'diagnostics_ops_summary') return JSON.stringify({
          ok: true,
          summary: { kinds: [{ kind: 'ai', count: 3, errors: 1, p50_ms: 20, p95_ms: 900, max_ms: 900 }] },
          recent: [{ kind: 'ai', name: 'translate:deepseek', ms: 900, ok: false,
                     at: '2026-12-12 02:30:00' }] });
        if (method === 'pick_dir') return 'D:/rec';
        return original(method, ...args);
      };
    });

    await page.evaluate(() => window.CftAppState.open());
    await page.locator('.appst-dialog').waitFor();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('尚未设置恢复点目录'));
    const text = await page.locator('.appst-dialog').innerText();
    assert(text.includes('恢复点') && text.includes('保留') && text.includes('间隔'));
    assert(text.includes('最近一次') && text.includes('尚未设置恢复点目录'));
    assert(await page.locator('[data-app-act="rec-create"]').isDisabled());
    ok('恢复点面板显示设置、空列表与不可用状态');

    assert.equal(await page.evaluate(() => window.__storageCalls), 0);
    assert((await page.locator('.appst-dialog').innerText()).includes('存储占用'));
    await page.locator('[data-app-act="storage-run"]').click();
    await page.waitForFunction(() => window.__storageCalls === 1);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('big.safetensors'));
    const storageText = await page.locator('.appst-dialog').innerText();
    assert(storageText.includes('总占用') && storageText.includes('10.0 KB'));
    assert(storageText.includes('未使用模型：1 个') && storageText.includes('媒体海报缓存'));
    ok('存储报告按需生成并展示分组与最大文件');
    await page.locator('[data-app-act="storage-copy"]').click();
    await page.waitForFunction(() => window.__copied.includes('big.safetensors'));
    ok('存储报告可复制 JSON');

    assert.equal(await page.evaluate(() => window.__locationCalls), 0);
    assert((await page.locator('.appst-dialog').innerText()).includes('存储位置'));
    await page.locator('[data-app-act="loc-run"]').click();
    await page.waitForFunction(() => window.__locationCalls === 1);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('模型目录 1'));
    const locText = await page.locator('.appst-dialog').innerText();
    assert(locText.includes('100.0 MB / 1.0 GB') && locText.includes('E: · 剩余 unknown'));
    assert(locText.includes('只读') && locText.includes('重复路径') && locText.includes('未设置：恢复点目录'));
    await page.locator('[data-app-act="loc-run"]').click();
    await page.waitForFunction(() => window.__locationCalls === 2);
    ok('存储位置按需巡检并展示卷、空间、只读与重复配置');

    assert.equal(await page.evaluate(() => window.__cacheCalls), 0);
    const cacheIdle = await page.locator('.appst-dialog').innerText();
    assert(cacheIdle.includes('媒体缓存') && cacheIdle.includes('默认不勾选'));
    await page.locator('[data-app-act="cache-run"]').click();
    await page.waitForFunction(() => window.__cacheCalls === 1);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('deadbeef.jpg'));
    const cacheText = await page.locator('.appst-dialog').innerText();
    assert(cacheText.includes('孤儿海报') && cacheText.includes('无主 .images'));
    assert(cacheText.includes('缺失行的海报暂保留 1 个'));
    assert(cacheText.includes('已选 0 项'));
    assert(await page.locator('[data-app-act="cache-recycle"]').isDisabled());
    ok('媒体缓存计划按需生成且默认不勾选');

    await page.locator('[data-app-cache="' + await page.evaluate(() => window.__posterPath) + '"]').check();
    assert(await page.locator('.appst-dialog').innerText().then((t) => t.includes('已选 1 项')));
    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-app-act="cache-recycle"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__recycleCalls.length), 0);
    ok('取消确认时零回收调用');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-app-act="cache-recycle"]').click();
    await page.waitForFunction(() => window.__recycleCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__recycleCalls[0]),
      await page.evaluate(() => ({ paths: [window.__posterPath], confirm: true })));
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已移入回收站 1 项'));
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('没有可回收的缓存项'));
    ok('确认后只回收勾选项并刷新计划');

    assert.equal(await page.evaluate(() => window.__missingCalls.plan), 0);
    const missIdle = await page.locator('.appst-dialog').innerText();
    assert(missIdle.includes('资源库缺失') && missIdle.includes('默认不勾选'));
    await page.locator('[data-app-act="miss-run"]').click();
    await page.waitForFunction(() => window.__missingCalls.plan === 1);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('E:/out/a.png'));
    const missText = await page.locator('.appst-dialog').innerText();
    assert(missText.includes('可重连') && missText.includes('歧义') && missText.includes('无匹配'));
    assert(missText.includes('已选 0 条'));
    assert(await page.locator('[data-app-act="miss-relink"]').isDisabled());
    assert(await page.locator('[data-app-act="miss-purge"]').isDisabled());
    ok('资源库缺失清单按需生成且默认不勾选');

    await page.locator('[data-app-miss="12"]').check();
    assert((await page.locator('.appst-dialog').innerText()).includes('已选 1 条'));
    await page.locator('[data-app-act="miss-relink"]').click();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('只能重连 1:1 匹配'));
    assert.equal(await page.evaluate(() => window.__missingCalls.relink.length), 0);
    ok('歧义项不能被重连且零调用');

    await page.locator('[data-app-miss="12"]').uncheck();
    await page.locator('[data-app-miss="11"]').check();
    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-app-act="miss-relink"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__missingCalls.relink.length), 0);
    ok('取消重连确认时零调用');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-app-act="miss-relink"]').click();
    await page.waitForFunction(() => window.__missingCalls.relink.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__missingCalls.relink[0]),
      { ids: ['11'], confirm: true });
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已重连 1 条缺失行'));
    ok('确认后只提交勾选项执行重连');

    await page.waitForFunction(() => window.__missingCalls.plan === 2);
    await page.locator('[data-app-miss="13"]').check();
    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-app-act="miss-purge"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__missingCalls.purge.length), 0);
    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-app-act="miss-purge"]').click();
    await page.waitForFunction(() => window.__missingCalls.purge.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__missingCalls.purge[0]),
      { ids: ['13'], confirm: true });
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已删除 1 条缺失索引行'));
    ok('清理缺失行取消零调用、确认后只提交勾选 id');

    assert.equal(await page.evaluate(() => window.__dbCalls.health.length), 0);
    assert((await page.locator('.appst-dialog').innerText()).includes('资源库数据库'));
    await page.locator('[data-app-act="db-run"]').click();
    await page.waitForFunction(() => window.__dbCalls.health.length === 1);
    assert.equal(await page.evaluate(() => window.__dbCalls.health[0]), false);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('quick_check 通过'));
    const dbText = await page.locator('.appst-dialog').innerText();
    assert(dbText.includes('可回收') && dbText.includes('最新快照'));
    assert(dbText.includes('media_library.db.pre-vacuum-20261027-120000.bak'));
    ok('数据库体检展示页数、空闲页、quick_check 与最新快照');

    await page.locator('[data-app-act="db-deep"]').click();
    await page.waitForFunction(() => window.__dbCalls.health.length === 2);
    assert.equal(await page.evaluate(() => window.__dbCalls.health[1]), true);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('深度完整性通过'));
    ok('深度完整性检查显式请求并展示结论');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-app-act="db-vacuum"]').click();
    await page.waitForFunction(() => window.__dbCalls.vacuum.length === 1);
    assert.equal(await page.evaluate(() => window.__dbCalls.vacuum[0]), false);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已取消压缩'));
    assert(!(await page.evaluate(() => window.__dbCalls.vacuum)).includes(true));
    ok('取消压缩确认时只读预览、零写入');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-app-act="db-vacuum"]').click();
    await page.waitForFunction(() => window.__dbCalls.vacuum.includes(true));
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已压缩'));
    const vacuumText = await page.locator('.appst-dialog').innerText();
    assert(vacuumText.includes('media_library.db.pre-vacuum-20261027-130000.bak'));
    assert(vacuumText.includes('1.0 MB → 1024.0 KB') || vacuumText.includes('2.0 MB → 1.0 MB'));
    ok('确认后压缩并显示快照路径与前后大小');

    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('模型归档'));
    const archiveIdle = await page.locator('.appst-dialog').innerText();
    assert(archiveIdle.includes('尚未设置归档目录') && archiveIdle.includes('还没有归档的模型'));
    assert(await page.locator('[data-app-act="arc-plan"]').isEnabled());
    ok('模型归档区块显示未设置状态');

    await page.locator('[data-app-act="arc-pick"]').click();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已选择归档目录'));
    await page.locator('[data-app-act="arc-save"]').click();
    await page.waitForFunction(() => window.__archiveSettingsCalls.length === 1);
    assert.equal(await page.evaluate(() => window.__archiveSettingsCalls[0]), 'D:/rec');
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('a.safetensors'));
    assert((await page.locator('.appst-dialog').innerText()).includes('已归档 1 个'));
    ok('保存归档目录后列出已归档模型');

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-app-act="arc-restore"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__archiveRestoreCalls.length), 0);

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-app-act="arc-restore"]').click();
    await page.waitForFunction(() => window.__archiveRestoreCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__archiveRestoreCalls[0]),
      { paths: ['C:/models/a.safetensors'], confirm: true });
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('已恢复 1 个模型'));
    ok('归档模型恢复需确认，取消零调用');

    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('备份健康'));
    assert(await page.locator('[data-app-act="health-run"]').isEnabled());
    await page.locator('[data-app-act="health-run"]').click();
    await page.waitForFunction(() => window.__healthCalls.length === 1);
    assert.equal(await page.evaluate(() => window.__healthCalls[0]), false);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('CFT-recovery-20261027-120000.zip'));
    const healthText = await page.locator('.appst-dialog').innerText();
    assert(/可恢复\s*1/.test(healthText) && /不可恢复\s*1/.test(healthText));
    assert(healthText.includes('清单条目缺失') && healthText.includes('状态文件 .bak：可恢复 1 个'));
    ok('备份结构检查展示可恢复/不可恢复与 .bak 状态');

    await page.locator('[data-app-act="health-deep"]').click();
    await page.waitForFunction(() => window.__healthCalls.length === 2);
    assert.equal(await page.evaluate(() => window.__healthCalls[1]), true);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('哈希不一致'));
    assert((await page.locator('.appst-dialog').innerText()).includes('深度 失败'));
    ok('深度校验显式请求并展示哈希失败');

    await page.locator('[data-app-act="rec-pick"]').click();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('D:/rec'));
    await page.locator('[data-app-act="rec-save"]').click();
    await page.waitForFunction(() => window.__settingsCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__settingsCalls[0]), [false, 'D:/rec', 5, 7]);
    await page.waitForFunction(() => !document.querySelector('[data-app-act="rec-create"]').disabled);
    ok('选择目录并保存后恢复点目录生效');

    await page.locator('[data-app-rec="keep"]').fill('9');
    await page.locator('[data-app-act="rec-create"]').click();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('未保存的修改'));
    assert.equal(await page.evaluate(() => window.__createCalls.length), 0);
    ok('未保存的保留数会阻止创建');

    await page.locator('[data-app-act="rec-save"]').click();
    await page.waitForFunction(() => window.__settingsCalls.length === 2);
    assert.deepEqual(await page.evaluate(() => window.__settingsCalls[1]), [false, 'D:/rec', 9, 7]);

    await page.evaluate(() => { window.__confirm = false; });
    await page.locator('[data-app-act="rec-create"]').click();
    await page.waitForTimeout(120);
    assert.equal(await page.evaluate(() => window.__createCalls.length), 0);
    ok('取消创建时零调用');

    await page.evaluate(() => { window.__confirm = true; });
    await page.locator('[data-app-act="rec-create"]').click();
    await page.waitForFunction(() => window.__createCalls.length === 1);
    assert.deepEqual(await page.evaluate(() => window.__createCalls[0]), [true]);
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('CFT-recovery-20261026-120000.zip'));
    const after = await page.locator('.appst-dialog').innerText();
    assert(after.includes('已创建恢复点') && after.includes('已回收 1 个旧恢复点'));
    assert(after.includes('共 1 个'));
    ok('确认后创建恢复点并显示轮换结果');

    await page.locator('[data-app-act="rec-preview"]').click();
    await page.waitForFunction(() => window.__previewCalls.length === 1);
    assert.equal(await page.evaluate(() => window.__previewCalls[0]),
      'D:/rec/CFT-recovery-20261026-120000.zip');
    await page.locator('.appst-preview').waitFor();
    const preview = await page.locator('.appst-preview').innerText();
    assert(preview.includes('恢复预览') && preview.includes('user_config.json'));
    assert(preview.includes('保留本机当前 API Key'));
    ok('恢复点可载入既有恢复预览并保留密钥选择');

    await page.locator('[data-app-act="restore-cancel"]').click();
    await page.waitForFunction(() => !document.querySelector('.appst-preview'));
    ok('取消恢复预览不写入');

    await page.locator('[data-app-act="diag-files"]').click();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('CFT-support-20261027-120000.zip'));
    assert((await page.locator('.appst-dialog').innerText()).includes('2.0 KB'));
    ok('诊断区列出已生成的支持包');

    await page.locator('[data-app-act="diag-ops"]').click();
    await page.waitForFunction(() => document.querySelector('.appst-dialog').innerText.includes('translate:deepseek'));
    const opsText = await page.locator('.appst-dialog').innerText();
    assert(opsText.includes('p95 900 ms') && opsText.includes('失败'));
    ok('诊断区显示 AI / RPC 调用的 p50/p95 与最近失败');

    await page.evaluate(() => CftOverlays.dismiss(['dialogs']));
    await page.locator('.appst-dialog').waitFor({ state: 'detached' });
    ok('数据与备份面板可被 AI 安全关闭');
    assert.equal(errors.length, 0, JSON.stringify(errors));
    ok('无前端异常');
    console.log('PASS ' + passed + ' app backup UI checks');
  } finally {
    await browser.close();
    server.close();
  }
})().catch((e) => { console.error(e); process.exitCode = 1; server.close(); });
