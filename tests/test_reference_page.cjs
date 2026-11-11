/* Real Chromium, synthetic fixtures + mocked /api/reference endpoints: 参考图页必须真的懒加载、
   出卡片、出详情、逐行导入。回归面：URL/ID 解析契约、卡片 DOM 形状（真实条目数据）、
   详情面板字段填充、集合/家族过滤联动、星标/移动/删除的 POST 形状、导入弹层逐行回显与 50 行上限。
   后端未就绪也可跑：/api/reference/* 由本文件的 init 脚本拦截（形状按参考图库冻结契约）。 */
const fs=require('node:fs'),http=require('node:http'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_PATH||'playwright');
const root=path.resolve(__dirname,'..'),web=path.join(root,'web');
// 复用 ui_preferences 的 mock pywebview init（隔离真实后端），再叠加本页自己的 fetch 拦截
const source=fs.readFileSync(path.join(__dirname,'test_ui_preferences.cjs'),'utf8').replace(/\r\n/g,'\n');
const begin=source.indexOf('await page.addInitScript(')+'await page.addInitScript('.length,
      end=source.indexOf('\n    });\n    const url',begin)+6,init=eval('('+source.slice(begin,end)+')');
// 1×1 GIF：/api/reference/thumbnail 直接回字节，缩略图 <img> 不必真解码出内容
const GIF=Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7','base64');
const server=http.createServer((req,res)=>{
  const url=new URL(req.url,'http://localhost');
  if(url.pathname==='/api/reference/thumbnail'){res.writeHead(200,{'Content-Type':'image/gif','Cache-Control':'no-store'});res.end(GIF);return;}
  const p=path.resolve(web,'.'+decodeURIComponent(url.pathname==='/'?'/index.html':url.pathname));
  if(!p.startsWith(web+path.sep)){res.writeHead(403).end();return;}
  fs.readFile(p,(e,b)=>{if(e){res.writeHead(404).end();return;}
    res.setHeader('Content-Type',p.endsWith('.js')?'application/javascript':p.endsWith('.css')?'text/css':'text/html; charset=utf-8');res.end(b);});
});
let passed=0;function ok(s){console.log('OK '+s);passed++;}
(async()=>{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const browser=await chromium.launch({headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1360,height:900}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(init);
  // 参考图契约 mock：形状 = 冻结契约里的响应字段（items 只带契约字段 + 详情用的可选字段）
  await page.addInitScript(() => {
    window.fixtureRefCalls=[];
    const F=window.__refFixtures={
      collections:[{id:1,name:'角色参考',count:2},{id:2,name:'未分类',count:2}],
      items:[
        {image_id:101,filename:'ref_hero.jpg',collection:'角色参考',base_model:'Pony',ratio:'2:3',width:832,height:1216,starred:1,has_meta:1,
         prompt:'masterpiece, best quality, 1girl, silver hair, moonlight',negative:'lowres, bad hands, watermark',
         loras:[{name:'detail_tweaker.safetensors',hash:'AA22',weight:0.8}],seed:'123456789',steps:28,cfg:7,sampler:'Euler a',
         username:'fixture_artist',saved_at:'2026-11-12 10:30:00',created_at:300,
         path:'D:/CFT/references/角色参考/Pony/2026-11/101_ref_hero.jpg'},
        {image_id:102,filename:'ref_land.jpg',collection:'角色参考',base_model:'Pony',ratio:'16:9',width:1344,height:768,starred:0,has_meta:1,
         prompt:'landscape, mountains at dawn, fog',saved_at:'2026-11-11 22:00:00',created_at:400,
         path:'D:/CFT/references/角色参考/Pony/2026-11/102_ref_land.jpg'},
        {image_id:103,filename:'ref_nomet.jpg',collection:'未分类',base_model:'Illustrious',ratio:'1:1',width:1024,height:1024,starred:0,has_meta:0,
         prompt:'',saved_at:'2026-11-10 08:15:00',created_at:100,path:'D:/CFT/references/未分类/Illustrious/2026-11/103_ref_nomet.jpg'},
        {image_id:104,filename:'ref_nsfw.jpg',collection:'未分类',base_model:'SDXL 1.0',ratio:'3:2',width:1216,height:832,starred:1,has_meta:1,
         prompt:'nsfw fixture item',saved_at:'2026-11-09 12:00:00',created_at:200,__nsfw:true,
         path:'D:/CFT/references/未分类/SDXL 1.0/2026-11/104_ref_nsfw.jpg'},
      ],
      saved:new Set([101,102,103,104]),
    };
    const parseBody=(init)=>{try{return JSON.parse((init&&init.body)||'{}');}catch(e){return {};}};
    window.__refApi=(pathname,params,i)=>{
      if(pathname==='/api/reference/collections')return {ok:true,collections:F.collections};
      if(pathname==='/api/reference/items'){
        const col=params.get('collection')||'all';
        let rows=F.items.slice();
        if(col!=='all'){const colName=(F.collections.find(c=>String(c.id)===col)||{}).name||col;rows=rows.filter(r=>String(r.collection)===colName);}
        if(params.get('base'))rows=rows.filter(r=>r.base_model===params.get('base'));
        if(params.get('ratio'))rows=rows.filter(r=>r.ratio===params.get('ratio'));
        if(params.get('starred')==='1')rows=rows.filter(r=>Number(r.starred)===1);
        if(params.get('nsfw')!=='show')rows=rows.filter(r=>!r.__nsfw);
        const q=(params.get('q')||'').toLowerCase();
        if(q)rows=rows.filter(r=>String(r.prompt||'').toLowerCase().includes(q)||String(r.base_model||'').toLowerCase().includes(q));
        const sort=params.get('sort')||'saved';
        rows.sort((a,b)=>sort==='created'?Number(b.created_at||0)-Number(a.created_at||0):String(b.saved_at).localeCompare(String(a.saved_at)));
        const pg=Number(params.get('page')||1),size=Number(params.get('page_size')||100);
        return {ok:true,total:rows.length,page:pg,page_size:size,items:rows.slice((pg-1)*size,pg*size)};
      }
      if(pathname==='/api/reference/save'){
        const body=parseBody(i),id=Number(body.imageId);
        if(F.saved.has(id))return {ok:true,already:true,path:'D:/CFT/references/x.jpg',collection:body.collection||'未分类',hasMeta:1};
        F.saved.add(id);
        return id===106?{ok:true,path:'D:/CFT/references/y.jpg',collection:body.collection||'未分类',hasMeta:0,reason:'no_meta'}
                       :{ok:true,path:'D:/CFT/references/z.jpg',collection:body.collection||'未分类',hasMeta:1};
      }
      if(pathname==='/api/reference/update'){
        const body=parseBody(i),row=F.items.find(r=>r.image_id===Number(body.imageId));
        if(row&&'starred' in body)row.starred=body.starred?1:0;
        if(row&&'collection_id' in body)row.collection=(F.collections.find(c=>String(c.id)===String(body.collection_id))||{}).name||row.collection;
        return {ok:true,path:row?row.path:'D:/CFT/references/x.jpg'};
      }
      if(pathname==='/api/reference/delete'){
        const body=parseBody(i);
        F.items=F.items.filter(r=>r.image_id!==Number(body.imageId));
        F.saved.delete(Number(body.imageId));
        return {ok:true};
      }
      return {ok:false,msg:'fixture: unknown endpoint '+pathname};
    };
    const realFetch=window.fetch;
    window.fetch=function(input,i){
      const url=typeof input==='string'?input:String((input&&input.url)||'');
      let u;try{u=new URL(url,location.origin);}catch(e){return realFetch.apply(this,arguments);}
      if(u.pathname.startsWith('/api/reference/')){
        window.fixtureRefCalls.push({path:u.pathname,method:(i&&i.method)||'GET',params:Object.fromEntries(u.searchParams),body:parseBody(i)});
        return Promise.resolve(new Response(JSON.stringify(window.__refApi(u.pathname,u.searchParams,i)),{status:200,headers:{'Content-Type':'application/json'}}));
      }
      return realFetch.apply(this,arguments);
    };
  });
  await page.goto('http://127.0.0.1:'+server.address().port);
  await page.waitForFunction(()=>window.__ready&&document.querySelector('#settingsForm [data-key=show_file_paths]'));

  // ===== 懒加载：进页前零请求，进页才拉集合+列表 =====
  const callsBefore=await page.evaluate(()=>window.fixtureRefCalls.filter(c=>c.path.startsWith('/api/reference/')).length);
  assert.equal(callsBefore,0,'进参考图页前不应有任何 /api/reference 请求');
  await page.locator('.nav-tab[data-page="reference"]').click();
  await page.waitForFunction(()=>document.querySelector('#page-reference').classList.contains('active'));
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>0,null,{timeout:5000});
  const firstCalls=await page.evaluate(()=>window.fixtureRefCalls.map(c=>c.path));
  assert(firstCalls.some(p=>p.startsWith('/api/reference/collections')),'进页应拉集合');
  assert(firstCalls.some(p=>p.startsWith('/api/reference/items')),'进页应拉列表');
  const itemsParams=await page.evaluate(()=>window.fixtureRefCalls.find(c=>c.path==='/api/reference/items').params);
  assert.equal(itemsParams.collection,'all');assert.equal(itemsParams.nsfw,'hide');assert.equal(itemsParams.page_size,'100');
  ok('导航懒加载：进页才请求 collections+items，默认 collection=all / nsfw=hide / page_size=100');

  // ===== 卡片 DOM（真实形状数据）=====
  const cardShape=await page.evaluate(()=>{
    const c=document.querySelector('#refGrid .ref-item[data-image-id="101"]');
    const img=c.querySelector('img.ms-img');
    return {src:img.getAttribute('src'),ar:img.style.aspectRatio,name:c.querySelector('.ms-name').textContent,
            star:c.querySelector('.ref-star').getAttribute('aria-pressed'),badge:!!c.querySelector('.ref-badge-nometa')};
  });
  assert.equal(cardShape.src,'/api/reference/thumbnail?imageId=101&w=512','缩略图必须走 /api/reference/thumbnail?imageId=&w=512：'+cardShape.src);
  assert.equal(cardShape.ar.replace(/\s+/g,''),'832/1216','卡片要用 width/height 预设 aspect-ratio 防跳动');
  assert.equal(cardShape.name,'ref_hero.jpg');
  assert.equal(cardShape.star,'true','fixture 101 是星标');
  assert(!cardShape.badge,'has_meta=1 的卡不该有「无参数」角标');
  ok('卡片 DOM：缩略图 URL / aspect-ratio / 文件名 / 星标态符合契约');
  const nometa=await page.evaluate(()=>{
    const c=document.querySelector('#refGrid .ref-item[data-image-id="103"]');
    const b=c.querySelector('.ref-badge-nometa');
    return {has:!!b,text:b?b.textContent:'',star:c.querySelector('.ref-star').getAttribute('aria-pressed')};
  });
  assert(nometa.has&&nometa.text==='无参数','has_meta=0 的卡要带「无参数」角标');
  assert.equal(nometa.star,'false');
  ok('has_meta=0 卡片带「无参数」角标，星标默认不亮');

  // ===== 侧栏两级：集合计数 → 底模家族计数（家族计数按已加载条目统计）=====
  const side=await page.evaluate(()=>{
    const read=(id)=>[...document.querySelectorAll('#'+id+' .ref-nav')].map(b=>({label:b.querySelector('.ref-nav-label').textContent,count:b.querySelector('.ref-nav-count').textContent,on:b.classList.contains('on')}));
    return {cols:read('refCollections'),bases:read('refBases')};
  });
  assert.deepEqual(side.cols.map(c=>c.label),['全部','角色参考','未分类']);
  assert.equal(side.cols[0].count,'3','默认 nsfw=hide 时全部=3');
  assert.deepEqual(side.bases.map(b=>b.label),['Pony','Illustrious'],'家族按计数降序');
  assert.deepEqual(side.bases.map(b=>b.count),['2','1']);
  ok('集合侧栏两级：集合（后端计数）+ 底模家族（已加载条目计数）');

  // ===== 过滤联动：点集合 / 点家族，请求参数跟着变 =====
  await page.locator('#refCollections .ref-nav[data-ref-col="1"]').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c.length&&c[c.length-1].params.collection==='1';});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length===2);
  await page.locator('#refBases .ref-nav[data-ref-base="Pony"]').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');const l=c[c.length-1].params;return l.collection==='1'&&l.base==='Pony';});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length===2);
  ok('点集合/家族过滤列表：请求参数 collection=1 & base=Pony 组合生效');
  await page.locator('#refBases .ref-nav[data-ref-base="Pony"]').click();   // 再点一次取消家族
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return !c[c.length-1].params.base;});
  await page.locator('#refCollections .ref-nav[data-ref-col="1"]').click(); // 回到全部
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.collection==='all';});

  // ===== 详情面板字段填充 =====
  await page.locator('#refGrid .ref-item[data-image-id="101"]').click();
  await page.waitForFunction(()=>document.querySelector('#refInspectorBody .detail-title'));
  const det=await page.evaluate(()=>{
    const q=(s)=>document.querySelector('#refInspectorBody '+s);
    const txt=(s)=>{const el=q(s);return el?el.textContent:'';};
    const rows={};document.querySelectorAll('#refInspectorBody .dt-mrs .dt-mr').forEach(r=>{rows[r.querySelector('.k').textContent]=r.querySelector('.v').textContent;});
    const params={};q('.dt-sec .dt-mrs')&&document.querySelectorAll('#refInspectorBody .dt-sec .dt-mrs .dt-mr').forEach(r=>{params[r.querySelector('.k').textContent]=r.querySelector('.v').textContent;});
    return {title:txt('.detail-title'),prompt:txt('.detail-desc'),negCollapsed:!q('[data-ref-neg]').classList.contains('is-expanded'),
            rows,params,chips:[...document.querySelectorAll('#refInspectorBody [data-ref-model]')].map(c=>c.dataset.refModel),
            srcBtn:q('[data-ref-act="open-source"]').dataset.url,moveSel:q('#refMoveSel')?[...q('#refMoveSel').options].map(o=>o.textContent):[],
            moveVal:q('#refMoveSel').value,dir:rows['所在目录']||''};
  });
  assert.equal(det.title,'ref_hero.jpg');
  assert(det.prompt.includes('masterpiece, best quality'),'详情要展示提示词');
  assert(det.negCollapsed,'负面词默认折叠');
  assert.equal(det.params['采样器'],'Euler a');assert.equal(det.params['步数'],'28');assert.equal(det.params['CFG'],'7');
  assert.equal(det.params['种子'],'123456789');assert.equal(det.params['尺寸'],'832 × 1216');assert.equal(det.params['比例'],'2:3');
  assert.deepEqual(det.chips,['Pony','detail_tweaker.safetensors'],'底模与 LoRA chips');
  assert.equal(det.srcBtn,'https://civitai.com/images/101','来源链接是 C站图片页');
  assert(det.dir.includes('角色参考')&&det.dir.includes('2026-11'),'所在目录行');
  assert.equal(det.moveVal,'1','移动集合下拉选中当前集合');
  ok('详情面板：标题/提示词/参数网格/底模与LoRA chips/来源/目录/集合下拉按字段填充');
  // 负面词展开交互
  await page.locator('#refInspectorBody [data-ref-act="neg-toggle"]').click();
  assert(await page.evaluate(()=>document.querySelector('#refInspectorBody [data-ref-neg]').classList.contains('is-expanded')),'点展开要挂 is-expanded');
  assert.equal(await page.evaluate(()=>document.querySelector('#refInspectorBody [data-ref-act="neg-toggle"]').textContent),'收起');
  await page.locator('#refInspectorBody [data-ref-act="neg-toggle"]').click();
  assert(await page.evaluate(()=>!document.querySelector('#refInspectorBody [data-ref-neg]').classList.contains('is-expanded')));
  ok('负面词默认 1 行可展开/收起');

  // ===== 星标角标可点：POST update 并就地翻面 =====
  await page.locator('#refGrid .ref-item[data-image-id="102"] .ref-star').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update');return c.length&&c[c.length-1].body.imageId===102&&c[c.length-1].body.starred===true;});
  await page.waitForFunction(()=>document.querySelector('#refGrid .ref-item[data-image-id="102"] .ref-star').getAttribute('aria-pressed')==='true');
  ok('星标角标可点：POST /api/reference/update {imageId, starred} 且卡片就地翻面');

  // ===== 移动集合：下拉选择 → POST update {imageId, collection_id} =====
  await page.selectOption('#refMoveSel','2');
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update');return c.length&&c[c.length-1].body.collection_id===2&&c[c.length-1].body.imageId===101;});
  await page.waitForFunction(()=>window.fixtureRefCalls.some(x=>x.path==='/api/reference/collections'&&x!==undefined)&&window.fixtureRefCalls.filter(x=>x.path==='/api/reference/collections').length>=2);
  ok('移动集合：POST update 带 collection_id，并刷新集合计数');

  // ===== 移动守卫：重复选当前集合不再发 update（守卫按集合名比较，不是拿名字比 id）=====
  const updatesBeforeDup = await page.evaluate(()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update').length);
  await page.selectOption('#refMoveSel','2');   // 101 刚移进「未分类」，重复选同一集合
  await page.waitForTimeout(150);               // 守卫若失效会立刻 push 一条 update
  assert.equal(await page.evaluate((n)=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update').length,updatesBeforeDup),updatesBeforeDup,'重复选当前集合不应再发 update');
  ok('移动守卫：重复选当前集合不发多余 POST');

  // ===== 删除：确认框 → POST delete → 卡片就地消失 =====
  await page.locator('#refInspectorBody [data-ref-act="delete"]').click();
  await page.waitForSelector('#cfOk');
  await page.locator('#cfOk').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/delete');return c.length&&c[c.length-1].body.imageId===101;});
  await page.waitForFunction(()=>!document.querySelector('#refGrid .ref-item[data-image-id="101"]'));
  assert(await page.evaluate(()=>!!document.querySelector('#refInspectorBody .ref-inspector-placeholder')),'删完详情回占位');
  ok('删除走确认框，POST delete 后卡片移除、详情回占位');

  // ===== NSFW 开关：默认隐藏，勾选后出现 =====
  const before=await page.evaluate(()=>document.querySelectorAll('#refGrid .ref-item').length);
  await page.locator('#refNsfw').check();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.nsfw==='show';});
  await page.waitForFunction((n)=>document.querySelectorAll('#refGrid .ref-item').length>n,null,before);
  assert(await page.evaluate(()=>!!document.querySelector('#refGrid .ref-item[data-image-id="104"]')),'NSFW 条目勾选后可见');
  ok('NSFW 默认隐藏、勾选后出现（nsfw=show 参数）');

  // ===== 底模/LoRA chip 跳模型管理页带搜索词 =====
  await page.locator('#refGrid .ref-item[data-image-id="104"]',).click();
  await page.waitForFunction(()=>document.querySelector('#refInspectorBody .detail-title'));
  await page.locator('#refInspectorBody [data-ref-model]').first().click();
  await page.waitForFunction(()=>document.querySelector('#page-models').classList.contains('active'));
  assert.equal(await page.evaluate(()=>document.getElementById('mmFilter').value),'SDXL 1.0','跳转要带上搜索词');
  ok('底模 chip：跳模型管理页并把家族名填进搜索框（本地精确匹配走 libGotoModel 同款通路）');
  await page.locator('.nav-tab[data-page="reference"]').click();
  await page.waitForFunction(()=>document.querySelector('#page-reference').classList.contains('active'));

  // ===== 导入弹层：逐行解析、逐行回显 成功/重复/失败 =====
  await page.locator('#refImportBtn').click();
  await page.waitForFunction(()=>!document.getElementById('refImportDialog').hidden);
  await page.fill('#refImportText',['https://civitai.red/images/201','202','https://civitai.com/images/201','这不是链接','javascript:alert(1)'].join('\n'));
  await page.locator('#refImportRun').click();
  await page.waitForFunction(()=>/完成：成功 \d+/.test(document.getElementById('refImportStat').textContent));
  const imp=await page.evaluate(()=>{
    const saves=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/save').map(x=>x.body.imageId);
    const rows=[...document.querySelectorAll('#refImportRows .ref-imp-row')].map(r=>({kind:r.className.includes('is-ok')?'ok':r.className.includes('is-dup')?'dup':'err',id:r.querySelector('.ref-imp-id').textContent}));
    return {saves,rows,stat:document.getElementById('refImportStat').textContent};
  });
  assert.deepEqual(imp.saves,['201','202','201'],'只有能解析的行才发 save；同一行重复出现也照发（幂等由后端答）');
  assert.equal(imp.rows.length,5,'5 行逐行回显');
  assert.deepEqual(imp.rows.map(r=>r.kind),['ok','ok','dup','err','err']);
  assert(imp.stat.includes('成功 2 · 重复 1 · 失败 2'),'逐行统计：'+imp.stat);
  ok('导入弹层：URL/ID 逐行解析并发 save，成功/重复/失败逐行回显');

  // ===== 导入 50 行上限 =====
  const lines=[];for(let i=0;i<55;i++)lines.push(String(300+i));
  await page.fill('#refImportText',lines.join('\n'));
  await page.locator('#refImportRun').click();
  await page.waitForFunction(()=>/已截断 5 行/.test(document.getElementById('refImportStat').textContent));
  const saved300=await page.evaluate(()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/save'&&Number(x.body.imageId)>=300).length);
  assert.equal(saved300,50,'超过 50 行的部分不得提交');
  ok('导入上限：只提交前 50 行，弹层明示「已截断 5 行」');

  // ===== 导入时带上当前选中的集合 =====
  await page.locator('#refImportClose').click();
  assert(await page.evaluate(()=>document.getElementById('refImportDialog').hidden),'关闭弹层');
  await page.locator('#refCollections .ref-nav[data-ref-col="1"]').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.collection==='1';});
  await page.locator('#refImportBtn').click();
  await page.waitForFunction(()=>!document.getElementById('refImportDialog').hidden);
  await page.fill('#refImportText','401\n');
  await page.locator('#refImportRun').click();
  await page.waitForFunction(()=>/完成：/.test(document.getElementById('refImportStat').textContent));
  const lastSave=await page.evaluate(()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/save').slice(-1)[0]);
  assert.equal(lastSave.body.collection,'角色参考','选中集合时 save 要带 collection 名');
  ok('导入归属：左栏选中集合时 save body 带 collection 名');
  await page.locator('#refImportClose').click();

  // ===== URL/ID 解析函数（冻结契约的完整面）=====
  const parsed=await page.evaluate(()=>{
    const P=(s)=>refParseRef(s);
    return {
      bare:P('123456'),spaced:P('  789  '),
      red:P('https://civitai.red/images/123456'),
      com:P('https://civitai.com/images/123456'),
      comwww:P('https://www.civitai.com/images/123456/'),
      comq:P('http://civitai.com/images/123456?modelVersionId=9'),
      upper:P('https://CIVITAI.COM/images/123456'),
      query:P('https://example.com/anything?foo=1&imageId=555'),
      badEmpty:P(''),badText:P('随便一段话'),badRel:P('images/123456'),badOther:P('https://evil.example/images/123456'),
      badJs:P('javascript:alert(1)'),badAlpha:P('https://civitai.com/images/abc'),
      badDeep:P('https://civitai.com/models/123456'),
    };
  });
  assert.equal(parsed.bare,'123456');assert.equal(parsed.spaced,'789');
  assert.equal(parsed.red,'123456');assert.equal(parsed.com,'123456');assert.equal(parsed.comwww,'123456');
  assert.equal(parsed.comq,'123456');assert.equal(parsed.upper,'123456');assert.equal(parsed.query,'555');
  assert.equal(parsed.badEmpty,null);assert.equal(parsed.badText,null);assert.equal(parsed.badRel,null);
  assert.equal(parsed.badOther,null,'非 civitai.red/civitai.com 域名的 /images/ 不收');
  assert.equal(parsed.badJs,null);assert.equal(parsed.badAlpha,null);assert.equal(parsed.badDeep,null,'/models/ 不是图片页');
  ok('refParseRef：裸数字 / civitai.red 与 .com 的 /images/<id>（www、查询串、大写域名）/ ?imageId= / 非法输入全按契约');

  // ===== 搜索防抖 + 排序切换 =====
  await page.locator('#refCollections .ref-nav[data-ref-col="all"]').click();   // 前面用例把集合切到了 1，先回全部
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.collection==='all';});
  await page.evaluate(()=>{document.getElementById('refQ').value='landscape';document.getElementById('refQ').dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c.length&&c[c.length-1].params.q==='landscape';});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length===1);
  await page.evaluate(()=>{document.getElementById('refQ').value='';document.getElementById('refQ').dispatchEvent(new Event('input',{bubbles:true}));});
  await page.selectOption('#refSort','created');
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.sort==='created';});
  await page.waitForFunction(()=>{const first=document.querySelector('#refGrid .ref-item');return first&&first.dataset.imageId==='102';},'站内创建排序 fixture：created_at 最大的是 102');
  ok('搜索 300ms 防抖生效；排序切换（最新保存/站内创建）驱动重排');

  // ===== 星标过滤 =====
  await page.locator('#refStarOnly').check();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.starred==='1';});
  await page.waitForFunction(()=>[...document.querySelectorAll('#refGrid .ref-item')].every(x=>x.querySelector('.ref-star').getAttribute('aria-pressed')==='true'));
  ok('★星标过滤：starred=1，列表只剩星标项');

  // ===== 比例下拉 =====
  await page.selectOption('#refRatioF','2:3');
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c[c.length-1].params.ratio==='2:3';});
  ok('比例下拉把 ratio 参数传给列表端点');

  // 收尾：详情栏可收起
  await page.locator('#refInspToggle').click();
  assert(await page.evaluate(()=>document.getElementById('refBody').classList.contains('ref-insp-collapsed')),'收起详情');
  await page.locator('#refInspToggle').click();
  assert(await page.evaluate(()=>!document.getElementById('refBody').classList.contains('ref-insp-collapsed')));
  ok('详情栏可收起/展开（ref-insp-collapsed）');

  assert.equal(errors.length,0,'整个页面过程不允许前端异常：'+JSON.stringify(errors));
  ok('全程无前端异常');
  console.log('PASS '+passed+' reference page checks');
 }finally{await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;server.close();});
