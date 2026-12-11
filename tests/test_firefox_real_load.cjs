/* Firefox 真扩展加载：用 WebDriver BiDi 临时安装 firefox-extension，再让扩展自己打开
 * popup.html，读回真实 moz-extension:// 页面。这里不把扩展目录当网页伺服，也不依赖
 * Selenium/geckodriver；Firefox 157 起自带 BiDi，`webExtension.install` 支持临时安装。
 *
 * 跑法（需要 Playwright 的 Firefox 与 CFT_FF_REAL=1）：
 *   CFT_FF_REAL=1 PLAYWRIGHT_BROWSERS_PATH=... node tests/test_firefox_real_load.cjs
 *
 * 安装的是临时副本：只在 background.scripts 末尾追加 test-open.js 负责开弹层，真实扩展文件
 * 原样复制；测完删副本与临时 profile。这样既走真实 manifest/background/权限，也不改仓库。
 */
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), net = require('node:net'), assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const root = path.resolve(__dirname, '..');
const srcExt = path.join(root, 'firefox-extension');
const EXT_ID = 'civitai-free-tool@advicesama.github.io';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let passed = 0;
const ok = (s) => { console.log('OK ' + s); passed++; };

function findFirefox() {
  if (process.env.FIREFOX_PATH && fs.existsSync(process.env.FIREFOX_PATH)) return process.env.FIREFOX_PATH;
  const base = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(root, '.tools', 'ms-playwright');
  if (!fs.existsSync(base)) return '';
  for (const name of fs.readdirSync(base)) {
    if (!name.startsWith('firefox-')) continue;
    const candidates = [
      path.join(base, name, 'firefox', 'firefox.exe'),
      path.join(base, name, 'firefox', 'firefox'),
    ];
    const hit = candidates.find((p) => fs.existsSync(p));
    if (hit) return hit;
  }
  return '';
}
function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.once('error', reject);
    s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => resolve(p)); });
  });
}
function makeExtCopy(base) {
  const ext = path.join(base, 'firefox-extension');
  fs.cpSync(srcExt, ext, { recursive: true });
  const manifestPath = path.join(ext, 'manifest.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  manifest.background.scripts.push('test-open.js');
  fs.writeFileSync(manifestPath, JSON.stringify(manifest, null, 2));
  fs.writeFileSync(path.join(ext, 'test-open.js'), [
    '// 仅测试副本：让真实扩展自己打开弹层，BiDi 才能拿到 moz-extension:// 页面。',
    'setTimeout(function () {',
    '  try { browser.tabs.create({ url: browser.runtime.getURL("popup.html"), active: true }); } catch (e) {}',
    '}, 700);',
    '',
  ].join('\n'));
  return ext;
}
function bidiValue(v) {
  if (!v || typeof v !== 'object') return v;
  if (Array.isArray(v.value)) {
    if (v.type === 'array') return v.value.map(bidiValue);
    return Object.fromEntries(v.value.map(([k, x]) => [k, bidiValue(x)]));
  }
  return bidiValue(v.value);
}
async function connect(pathname, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    try {
      const ws = new WebSocket(pathname);
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error('WebSocket 连接超时')), 3000);
        ws.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
        ws.addEventListener('error', () => { clearTimeout(timer); reject(new Error('WebSocket 连接失败')); }, { once: true });
      });
      return ws;
    } catch (e) {
      last = e;
      await sleep(250);
    }
  }
  throw last || new Error('无法连接 Firefox BiDi');
}
function client(ws) {
  let seq = 0;
  const pending = new Map();
  ws.addEventListener('message', (ev) => {
    let msg;
    try { msg = JSON.parse(String(ev.data)); } catch (_) { return; }
    if (!msg || msg.id == null) return;
    const p = pending.get(msg.id);
    if (!p) return;
    pending.delete(msg.id);
    if (msg.type === 'error') p.reject(new Error(msg.error + ': ' + msg.message));
    else p.resolve(msg.result);
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  return { send, close: () => ws.close() };
}

(async () => {
  if (!process.env.CFT_FF_REAL) {
    console.log('SKIP 真 Firefox：设置 CFT_FF_REAL=1 启用（需要 Playwright Firefox）');
    return;
  }
  const firefox = findFirefox();
  if (!firefox) {
    console.log('SKIP 真 Firefox：没有找到 Playwright Firefox，设置 PLAYWRIGHT_BROWSERS_PATH 或 FIREFOX_PATH');
    return;
  }
  const base = fs.mkdtempSync(path.join(os.tmpdir(), 'cft-ff-real-'));
  const profile = path.join(base, 'profile');
  fs.mkdirSync(profile);
  let proc = null, ws = null, api = null;
  try {
    const ext = makeExtCopy(base);
    const port = await freePort();
    proc = spawn(firefox, ['--headless', '--no-remote', '--profile', profile,
      '--remote-debugging-port', String(port), '-remote-allow-system-access'], {
      stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true,
    });
    let stderr = '';
    proc.stderr.on('data', (b) => { stderr = (stderr + b.toString()).slice(-4000); });
    ws = await connect('ws://127.0.0.1:' + port + '/session');
    api = client(ws);
    await api.send('session.new', { capabilities: {} });
    const installed = await api.send('webExtension.install', { extensionData: { type: 'path', path: ext } });
    assert.equal(installed.extension, EXT_ID, 'Firefox 必须安装固定扩展 ID');

    let popup = null;
    for (let i = 0; i < 40 && !popup; i++) {
      await sleep(400);
      const tree = await api.send('browsingContext.getTree', {});
      popup = (tree.contexts || []).find((c) => /\/popup\.html$/i.test(c.url || ''));
    }
    assert(popup, '扩展 background 打开 popup.html 后 BiDi 应能看到 moz-extension 页面；stderr：' + stderr.slice(-1000));
    assert(/^moz-extension:\/\//.test(popup.url), '弹层必须在 moz-extension:// 原点：' + popup.url);

    let info = null;
    for (let i = 0; i < 30 && !info; i++) {
      const raw = await api.send('script.evaluate', {
        expression: '({text:document.body.innerText,href:location.href,id:browser.runtime.id,version:browser.runtime.getManifest().version,hasBrowser:typeof browser,hasChrome:typeof chrome})',
        target: { context: popup.context }, awaitPromise: false,
      });
      const value = bidiValue(raw.result);
      if (value && value.text && value.text.includes('一键发送')) info = value;
      else await sleep(200);
    }
    assert(info, 'popup 应完成渲染并出现「一键发送」标题；stderr：' + stderr.slice(-1000));
    assert.equal(info.id, EXT_ID, 'popup 的 browser.runtime.id 必须是固定 ID');
    assert.equal(info.version, '1.9.2', 'Firefox 弹层版本应为 1.9.2');
    assert.equal(info.hasBrowser, 'object', 'popup 必须在真实 browser API 下运行');
    assert(info.href === popup.url, 'popup 不应被跳到其它页面：' + info.href);
    assert(info.text.includes('发送当前页到 CFT'), '弹层主按钮应可见');
    assert(info.text.includes('Firefox 版没有「一键归档」'), 'Firefox 能力差异说明应保留');
    let modeBound = false;
    for (let i = 0; i < 30 && !modeBound; i++) {
      const raw = await api.send('script.evaluate', {
        expression: 'typeof document.getElementById("modeBatch").onclick === "function"',
        target: { context: popup.context }, awaitPromise: false,
      });
      modeBound = bidiValue(raw.result) === true;
      if (!modeBound) await sleep(100);
    }
    assert(modeBound, '弹层脚本应在点击前完成事件绑定');
    const mode = bidiValue((await api.send('script.evaluate', {
      expression: '(function(){document.getElementById("modeBatch").click();return {batchHidden:document.getElementById("batchPanel").hidden,currentHidden:document.getElementById("currentPanel").hidden,pressed:document.getElementById("modeBatch").getAttribute("aria-pressed")};})()',
      target: { context: popup.context }, awaitPromise: false,
    })).result);
    assert.equal(mode.batchHidden, false, '点击「批量标签页」后批量面板应显示');
    assert.equal(mode.currentHidden, true, '点击「批量标签页」后当前页面板应隐藏');
    assert.equal(mode.pressed, 'true', '模式按钮 aria-pressed 应同步');
    ok('Firefox 157 真扩展：临时安装、真实 background 打开弹层，browser.runtime/版本/文案与点击均正确');

    await api.send('webExtension.uninstall', { extension: EXT_ID });
    ok('Firefox 真扩展：临时副本可干净卸载');
    console.log('PASS Firefox real extension load');
  } finally {
    try { if (api) await api.send('browser.close', {}); } catch (_) {}
    try { if (ws) ws.close(); } catch (_) {}
    await sleep(500);
    try { if (proc && proc.exitCode == null) proc.kill(); } catch (_) {}
    try { fs.rmSync(base, { recursive: true, force: true }); } catch (_) {}
  }
})().catch((e) => { console.error(e); process.exit(1); });
