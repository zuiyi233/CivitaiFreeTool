/* 扩展单一源码回归：共享文件字节一致、生成清单匹配、权限矩阵可读。
 * 跑法：node tests/test_extension_sources.cjs
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const assert = require('assert/strict');
const root = path.resolve(__dirname, '..');
let passed = 0;
const ok = (name) => { passed++; console.log('OK ' + name); };
const readJson = (rel) => JSON.parse(fs.readFileSync(path.join(root, rel), 'utf8'));
// 按 LF 归一化算哈希：Windows 的 core.autocrlf 会把工作区换成 CRLF，
// 那不是内容差异，不该让这份契约在本地假报错。
const hash = (rel) => {
  const raw = fs.readFileSync(path.join(root, rel)).toString('binary');
  return crypto.createHash('sha256')
    .update(Buffer.from(raw.replace(/\r\n/g, '\n'), 'binary')).digest('hex');
};

const manifest = readJson('extensions.json');
assert.equal(manifest.source, 'chrome-extension');
assert.equal(manifest.target, 'firefox-extension');
assert.ok(Array.isArray(manifest.shared) && manifest.shared.length >= 5);
ok('shared manifest present');

for (const rel of manifest.shared) {
  const a = path.join(root, manifest.source, rel);
  const b = path.join(root, manifest.target, rel);
  assert.ok(fs.existsSync(a), `missing source ${rel}`);
  assert.ok(fs.existsSync(b), `missing target ${rel}`);
  assert.equal(hash(path.join(manifest.source, rel)), hash(path.join(manifest.target, rel)),
    `shared file drifted: ${rel}`);
}
ok(`all ${manifest.shared.length} shared files byte-identical`);

const report = readJson('firefox-extension/shared-files.json');
assert.equal(report.source, manifest.source);
assert.equal(report.target, manifest.target);
for (const rel of manifest.shared) {
  assert.equal(report.files[rel], hash(path.join(manifest.source, rel)), `report stale: ${rel}`);
}
ok('generated hash report matches');

const chrome = readJson('chrome-extension/manifest.json');
const firefox = readJson('firefox-extension/manifest.json');
assert.equal(chrome.version, '2.10.1');
assert.equal(firefox.version, '1.9.3');
assert.equal(chrome.key.startsWith('MIIB'), true);
assert.equal(firefox.browser_specific_settings.gecko.id, 'civitai-free-tool@advicesama.github.io');
for (const perm of ['tabs', 'storage', 'contextMenus', 'alarms']) {
  assert.ok(chrome.permissions.includes(perm), `chrome missing ${perm}`);
  assert.ok(firefox.permissions.includes(perm), `firefox missing ${perm}`);
}
assert.ok(!firefox.permissions.includes('offscreen'), 'firefox must not claim offscreen');
assert.ok(!firefox.permissions.includes('scripting'), 'firefox must not claim scripting');
for (const spec of chrome.content_scripts) {
  assert.equal(spec.js[0], 'content/guard.js', 'guard 必须最先加载，才能回答 pageHealth');
}
ok('fixed IDs/version tracks and permission boundary');

const matrix = fs.readFileSync(path.join(root, 'docs/extension-permissions.md'), 'utf8');
for (const name of ['tabs', 'downloads', 'storage', 'scripting', 'offscreen']) {
  assert.ok(matrix.includes(name), `permission matrix missing ${name}`);
}
ok('permission matrix covers browser-specific APIs');

console.log(`\n${passed} checks passed`);
