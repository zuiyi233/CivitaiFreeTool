/* page-deps 纯逻辑自测：页面分类、图片资源合并、引用归一化；不发网络请求。 */
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm'), assert = require('node:assert/strict');
const ctx = vm.createContext({ URL, console });
vm.runInContext(fs.readFileSync(path.join(__dirname, 'page-deps.js'), 'utf8'), ctx, { filename: 'page-deps.js' });
const P = ctx.CftPageDeps;
let passed = 0;
const ok = (s) => { console.log('OK ' + s); passed++; };

assert.equal(P.classify('chrome://extensions').kind, 'other');
const model = P.classify('https://civitai.com/models/12345/some-name?modelVersionId=678&fileId=9');
assert.equal(model.kind, 'model');
assert.equal(model.modelId, '12345');
assert.equal(model.versionId, '678');
assert.equal(model.fileId, '9');
assert.equal(model.url, 'https://civitai.com/models/12345/some-name?modelVersionId=678&fileId=9');
assert.equal(P.classify('https://civitai.com:8443/models/1').kind, 'other');
assert.equal(P.classify('https://evil.example/models/1').kind, 'other');
ok('模型页只认白名单站点与合法 ID，端口/站外拒绝');

const image = P.classify('https://civitai.red/images/445566?foo=1');
assert.equal(image.kind, 'image');
assert.equal(image.imageId, '445566');
assert.equal(image.url, 'https://civitai.red/images/445566');
assert.equal(P.classify('https://civitai.com/images/445566/extra').kind, 'other');
ok('图片页只认 /images/{id}，不带查询串');

const refs = P.modelRefs(model, 'My Model | Civitai');
assert.deepEqual(JSON.parse(JSON.stringify(refs)), [{ name: 'My Model', modelId: '12345', modelVersionId: '678' }]);
assert.deepEqual(JSON.parse(JSON.stringify(P.modelRefs({ kind: 'model', modelId: '5' }, 'x'))), [{ name: 'x', modelId: '5' }]);
ok('模型页引用带模型/版本 ID，标题只作显示名');

const core = {
  resources: [
    { name: 'sub/base.safetensors', type: 'Checkpoint', weight: 1, hash: 'ab'.repeat(32) },
    { name: 'style.safetensors', type: 'LORA', weight: 0.8 },
    { name: 'leftover.safetensors', type: 'LORA', weight: 0.5 },
  ],
  civitaiResources: [
    { type: 'checkpoint', modelVersionId: 111 },
    { type: 'lora', modelVersionId: 222, modelId: 333 },
  ],
  modelVersionIds: [111, 222],
};
const imageRefs = P.imageRefs(core);
assert.equal(imageRefs.length, 3);
assert(imageRefs.some((r) => r.modelVersionId === '111' && r.name === 'base.safetensors' && r.sha256 === 'AB'.repeat(32)));
assert(imageRefs.some((r) => r.modelVersionId === '222' && r.modelId === '333' && r.name === 'style.safetensors' && r.type === 'LORA'));
assert(imageRefs.some((r) => r.name === 'leftover.safetensors' && !r.modelVersionId));
ok('图片引用按类型合并名称/哈希/版本 ID，剩余资源不丢');

const versionOnly = P.imageRefs({ resources: [], civitaiResources: [], modelVersionIds: [999] });
assert.deepEqual(JSON.parse(JSON.stringify(versionOnly)), [{ modelVersionId: '999' }]);
ok('只有版本 ID 时保留精确引用，不编造名称');

const bad = P.normalizeRefs([
  { name: 'x.safetensors', modelId: '12', modelVersionId: '34', type: 'lora', baseModel: 'SDXL' },
  { name: 'x.safetensors', modelVersionId: '34' },
  { name: 'D:/secret/x.safetensors', modelId: '0', modelVersionId: 'abc', path: 'D:/secret' },
  { name: 'y.safetensors', sha256: 'zz' },
  { name: 'z.safetensors', sha256: 'cd'.repeat(32) },
  { path: 'D:/only' },
]);
assert.equal(bad.length, 4);
assert.equal(bad[0].name, 'x.safetensors');
assert.equal(bad[0].modelId, '12');
assert.equal(bad[0].modelVersionId, '34');
assert.equal(bad[0].type, 'lora');
assert.equal(bad[0].baseModel, 'SDXL');
assert(!bad.some((r) => r.path));
assert(bad.some((r) => r.name === 'z.safetensors' && r.sha256 === 'CD'.repeat(32)));
ok('引用清洗去路径/斜杠名，非法 ID 与哈希被丢弃');
assert(P.hasWeights([{ name: 'model.safetensors' }, { name: 'note.txt' }]));
assert(!P.hasWeights([{ name: 'note.txt' }]));

const many = Array.from({ length: 60 }, (_, i) => ({ modelVersionId: String(i + 1) }));
assert.equal(P.normalizeRefs(many).length, P.MAX_REFS);
ok('引用上限 ' + P.MAX_REFS + ' 条');
console.log('PASS ' + passed + ' page dependency checks');
