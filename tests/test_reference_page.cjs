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
  if(url.pathname==='/api/reference/thumbnail'){
    // 999999 是 onerror 翻面 sentinel：让这张缩略图真的 404，验证 data-ph 变 fail
    if(url.searchParams.get('imageId')==='999999'){res.writeHead(404,{'Content-Type':'text/plain'});res.end('fixture: no such thumb');return;}
    res.writeHead(200,{'Content-Type':'image/gif','Cache-Control':'no-store'});res.end(GIF);return;
  }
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
      // facets 形状按契约 v1.1：{base: {家族: 计数}}，按 collection 过滤、不受 q/星标/NSFW 影响。
      // 初始值与已加载条目的本地计数一致（让既有侧栏断言保持稳定）；专门用例里会改成与本地计数
      // 不同的值来证明前端真的在消费 facets 而不是自己数。
      facets:{all:{Pony:2,Illustrious:1},1:{Pony:2},2:{Illustrious:1}},
      nextColId:9, dupCreate:false,
      importState:null, importFinish:false, importBusy:false, importCalls:[],
    };
    const parseBody=(init)=>{try{return JSON.parse((init&&init.body)||'{}');}catch(e){return {};}};
    window.__refApi=async(pathname,params,i)=>{
      if(window.__refDelay)await new Promise(r=>setTimeout(r,window.__refDelay));   // 停止/禁连点用例的节流钩子
      if(pathname==='/api/reference/collections'){
        if(((i&&i.method)||'GET')!=='GET'){
          const b=parseBody(i);
          if(b.action==='create'){
            // dupCreate：模拟「前端列表里还没有、后端其实已有」——create 报重名错的同时把集合"露"出来，
            // 之后重拉的列表就能拿到 id（真实后端：集合一直都在，只是前端列表过期）
            if(F.dupCreate){F.dupCreate=false;F.collections=F.collections.concat([{id:9,name:'未分类',count:1}]);return {ok:false,msg:'集合已存在'};}
            if(F.collections.some(c=>c.name===b.name))return {ok:false,msg:'集合已存在'};
            const id=F.nextColId++;F.collections=F.collections.concat([{id,name:String(b.name||''),count:0}]);
            return {ok:true,id,name:b.name};
          }
          return {ok:false,msg:'fixture: action not mocked'};
        }
        return {ok:true,collections:F.collections};
      }
      if(pathname==='/api/reference/items'){
        if(window.__refItemsFail)return {ok:false,msg:'fixture: 列表失败'};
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
        // facets 不受 q/ratio/starred/nsfw/sort/page 影响，只跟 collection 走（契约 v1.1 第 1 条）
        const facets={base:(col==='all'?F.facets.all:F.facets[col])||F.facets.all||{}};
        return {ok:true,total:rows.length,page:pg,page_size:size,items:rows.slice((pg-1)*size,pg*size),facets};
      }
      if(pathname==='/api/reference/save'){
        const body=parseBody(i),id=Number(body.imageId);
        if(id===777)return {ok:false,reason:'no_meta'};            // 受限图失败行：文案要指路扩展徽章
        if(id===778)return {ok:false,msg:'HTTP 500'};              // 英文/结构化报错的中文映射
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
      if(pathname==='/api/reference/import-user'){
        const body=parseBody(i);
        F.importCalls.push({kind:'start',body});
        if(String(body.author||'').includes('bad'))return {ok:false,reason:'bad_author',msg:'无法识别作者链接或用户名'};
        if(F.importBusy)return {ok:false,reason:'busy',msg:'已有参考图导入任务在运行'};
        F.importFinish=false;
        F.importState={running:true,job_id:'job-9',username:'6vidit9',collection:body.collection||'未分类',nsfw:body.nsfw||'all',max_count:Number(body.max_count)||0,total:0,done:0,pages:1,scanned:3,saved:1,skipped:1,failed:0,no_meta:0,processed:2,msg:'',error:'',error_code:'',cancelled:false,failures:[],last_error:'',result:{},root:'D:/CFT/references',free_bytes:5*1024*1024*1024};
        return {ok:true,started:true,job_id:'job-9',queued:false,root:'D:/CFT/references',free_bytes:5*1024*1024*1024,username:'6vidit9',collection:body.collection||'未分类',max_count:Number(body.max_count)||0,nsfw:body.nsfw||'all'};
      }
      if(pathname==='/api/reference/import-user/state'){
        F.importCalls.push({kind:'state',params:Object.fromEntries(params)});
        if(!F.importState)return {ok:true,state:null};
        let st=Object.assign({},F.importState);
        if(F.importFinish&&st.running){
          st=Object.assign(st,{running:false,saved:3,skipped:1,failed:0,no_meta:1,pages:2,scanned:6,processed:4,done:3,result:{saved:3,skipped:1,failed:0,no_meta:1,pages:2,scanned:6,cancelled:false,error:''}});
          F.importState=st;
        }
        return {ok:true,state:st};
      }
      if(pathname==='/api/reference/import-user/cancel'){
        F.importCalls.push({kind:'cancel',body:parseBody(i)});
        if(!F.importState||!F.importState.running)return {ok:false,msg:'没有正在运行的参考图导入任务'};
        F.importState=Object.assign({},F.importState,{running:false,cancelled:true,saved:1,result:{saved:1,skipped:1,failed:0,no_meta:0,pages:1,scanned:3,cancelled:true,error:''}});
        return {ok:true,msg:'已请求停止；当前下载完成后停止'};
      }
      return {ok:false,msg:'fixture: unknown endpoint '+pathname};
    };
    const realFetch=window.fetch;
    window.fetch=function(input,i){
      const url=typeof input==='string'?input:String((input&&input.url)||'');
      let u;try{u=new URL(url,location.origin);}catch(e){return realFetch.apply(this,arguments);}
      if(u.pathname.startsWith('/api/reference/')){
        window.fixtureRefCalls.push({path:u.pathname,method:(i&&i.method)||'GET',params:Object.fromEntries(u.searchParams),body:parseBody(i)});
        return window.__refApi(u.pathname,u.searchParams,i).then((body)=>new Response(JSON.stringify(body),{status:200,headers:{'Content-Type':'application/json'}}));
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

  // ===== 侧栏两级：集合计数 → 底模家族计数（家族计数吃契约 v1.1 的 facets）=====
  const side=await page.evaluate(()=>{
    const read=(id)=>[...document.querySelectorAll('#'+id+' .ref-nav')].map(b=>({label:b.querySelector('.ref-nav-label').textContent,count:b.querySelector('.ref-nav-count').textContent,on:b.classList.contains('on')}));
    return {cols:read('refCollections'),bases:read('refBases')};
  });
  assert.deepEqual(side.cols.map(c=>c.label),['全部','角色参考','未分类']);
  assert.equal(side.cols[0].count,'4','「全部」与集合行同口径（2+2），不再随 nsfw=hide 的筛选视图变小');
  assert.deepEqual(side.bases.map(b=>b.label),['Pony','Illustrious'],'家族按计数降序');
  assert.deepEqual(side.bases.map(b=>b.count),['2','1'],'家族计数来自 mock facets（初始与本地计数一致）');
  ok('集合侧栏两级：集合（后端计数）+ 底模家族（契约 facets）+ 全部徽标口径统一');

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

  // ================= 修复契约 v1.1（前端第 7-13 条）增补 =================

  // 前置用例把 ★过滤和比例下拉留在激活态，先清干净再进新用例
  await page.locator('#refStarOnly').uncheck();
  await page.selectOption('#refRatioF','');
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');const p=c.length?c[c.length-1].params:null;return p&&(!p.starred||p.starred==='0')&&!p.ratio;},null,{timeout:5000});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>0,null,{timeout:5000});

  // ===== 设置页新字段：reference_dir（照 archive_root 相邻键形态；空态文案指向设置的链路闭合）=====
  assert(await page.evaluate(()=>!!document.querySelector('#settingsForm [data-key="reference_dir"]')),'设置页要有「参考图目录」字段');
  ok('设置页新增 reference_dir 字段（与 archive_root 同形态相邻）');

  // ===== 详情面板消费新字段：负面词/LoRA/作者/所在目录/打开目录按钮启用 =====
  await page.evaluate(()=>{
    const F=window.__refFixtures;
    F.items=F.items.concat([{image_id:777777,filename:'ref_full.jpg',collection:'角色参考',base_model:'Pony',ratio:'2:3',width:832,height:1216,starred:0,has_meta:1,
      prompt:'full field fixture',negative:'blurry, extra fingers',
      loras:[{name:'fix_lora.safetensors',hash:'CC77',weight:0.7}],seed:'777',steps:30,cfg:6.5,sampler:'DPM++ 2M',
      username:'fixture_author',saved_at:'2026-11-12 08:00:00',created_at:0,
      path:'D:/CFT/references/角色参考/Pony/2026-11/777777_ref_full.jpg'}]);
  });
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>!!document.querySelector('#refGrid .ref-item[data-image-id="777777"]'),null,{timeout:5000});
  await page.locator('#refGrid .ref-item[data-image-id="777777"]').click();
  await page.waitForFunction(()=>document.querySelector('#refInspectorBody .detail-title'),null,{timeout:5000});
  const det2=await page.evaluate(()=>{
    const rows={};document.querySelectorAll('#refInspectorBody .dt-mrs .dt-mr').forEach(r=>{rows[r.querySelector('.k').textContent]=r.querySelector('.v').textContent;});
    const reveal=document.querySelector('#refInspectorBody [data-ref-act="reveal"]');
    return {rows,chips:[...document.querySelectorAll('#refInspectorBody [data-ref-model]')].map(c=>c.dataset.refModel),
            hasNeg:!!document.querySelector('#refInspectorBody [data-ref-neg]'),revealDisabled:reveal?reveal.disabled:null};
  });
  assert.equal(det2.rows['作者'],'fixture_author','作者按 items.username 显示');
  assert(det2.hasNeg,'负面词小节按字段出现');
  assert(det2.chips.includes('fix_lora.safetensors'),'LoRA chip 按字段出现');
  assert(det2.rows['所在目录'].includes('Pony')&&det2.rows['所在目录'].includes('2026-11'),'所在目录行按 items.path 派生');
  assert.equal(det2.revealDisabled,false,'索引返回 path 时打开目录按钮应启用');
  await page.locator('#refInspectorBody [data-ref-act="reveal"]').click();
  await page.waitForFunction(()=>{const c=window.fixtureCalls||[];return c.length&&c[c.length-1].method==='reveal_registered_path';},null,{timeout:5000});
  const revealCall=await page.evaluate(()=>window.fixtureCalls[window.fixtureCalls.length-1]);
  assert.equal(revealCall.args[0],'D:/CFT/references/角色参考/Pony/2026-11/777777_ref_full.jpg','打开目录走 api.call("reveal_registered_path", 文件路径)');
  ok('详情面板消费新字段：负面词/LoRA/作者/目录齐备，打开目录走 reveal_registered_path');

  // ===== 缩略图 onload→data-ph=ok / onerror→fail（metro 主题只在 [data-ph=ok] 才显示图）=====
  await page.evaluate(()=>{
    const F=window.__refFixtures,mk=(id,name)=>({image_id:id,filename:name,collection:'角色参考',base_model:'Pony',ratio:'2:3',width:832,height:1216,starred:0,has_meta:1,prompt:'ph fixture',saved_at:'2026-11-12 07:00:00',created_at:0,path:'D:/CFT/references/x/'+id+'.jpg'});
    F.items=F.items.concat([mk(888888,'ref_phok.jpg'),mk(999999,'ref_phfail.jpg')]);
  });
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>{const w=document.querySelector('#refGrid .ref-item[data-image-id="888888"] .ms-img-wrap');return w&&w.dataset.ph==='ok';},null,{timeout:5000});
  await page.waitForFunction(()=>{const w=document.querySelector('#refGrid .ref-item[data-image-id="999999"] .ms-img-wrap');return w&&w.dataset.ph==='fail';},null,{timeout:5000});
  ok('缩略图 img onload→data-ph=ok / onerror→fail（999999 由测试服务器回 404）');
  await page.evaluate(()=>{const F=window.__refFixtures;F.items=F.items.filter(r=>r.image_id!==888888&&r.image_id!==999999);});

  // ===== facets 消费：家族侧栏计数=后端分面（集合域、筛选免疫），mock 故意给与本地计数不同的值 =====
  await page.evaluate(()=>{window.__refFixtures.facets={all:{Pony:9,'未标注':4},1:{Pony:2}};});
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>{const b=[...document.querySelectorAll('#refBases .ref-nav')];return b.length===2&&b[0].querySelector('.ref-nav-count').textContent==='9'&&b[1].querySelector('.ref-nav-count').textContent==='4';},null,{timeout:5000});
  await page.evaluate(()=>{const q=document.getElementById('refQ');q.value='full field';q.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c.length&&c[c.length-1].params.q==='full field';},null,{timeout:5000});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length===1,null,{timeout:5000});
  assert.deepEqual(await page.evaluate(()=>[...document.querySelectorAll('#refBases .ref-nav')].map(b=>b.querySelector('.ref-nav-count').textContent)),['9','4'],'搜索过滤后家族计数不变（后端 facets，不是本地重数）');
  await page.evaluate(()=>{const q=document.getElementById('refQ');q.value='';q.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>1,null,{timeout:5000});
  await page.locator('#refCollections .ref-nav[data-ref-col="1"]').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c.length&&c[c.length-1].params.collection==='1';},null,{timeout:5000});
  await page.waitForFunction(()=>{const b=[...document.querySelectorAll('#refBases .ref-nav')];return b.length===1&&b[0].querySelector('.ref-nav-label').textContent==='Pony'&&b[0].querySelector('.ref-nav-count').textContent==='2';},null,{timeout:5000});
  await page.locator('#refCollections .ref-nav[data-ref-col="all"]').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c.length&&c[c.length-1].params.collection==='all';},null,{timeout:5000});
  ok('facets 消费：家族计数=后端分面（all/集合两域都按 facets 渲染，不受 q 影响）');

  // ===== 空态与加载失败分离（失败卡片 + 重试按钮）=====
  await page.evaluate(()=>{const q=document.getElementById('refQ');q.value='zzz_no_match';q.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length===0,null,{timeout:5000});
  assert(await page.evaluate(()=>!document.getElementById('refEmpty').hidden),'真空结果才显示空态');
  assert(await page.evaluate(()=>document.getElementById('refError').hidden),'空态时不出失败卡片');
  await page.evaluate(()=>{const q=document.getElementById('refQ');q.value='';q.dispatchEvent(new Event('input',{bubbles:true}));});
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>0,null,{timeout:5000});
  await page.evaluate(()=>{window.__refItemsFail=true;});
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>!document.getElementById('refError').hidden,null,{timeout:5000});
  assert(await page.evaluate(()=>document.getElementById('refEmpty').hidden),'失败时不得冒充空态');
  assert((await page.evaluate(()=>document.getElementById('refErrorMsg').textContent)).includes('列表失败'),'失败卡片带原因');
  assert.equal(await page.evaluate(()=>document.querySelectorAll('#refGrid .ref-item').length),0,'失败时清空网格');
  await page.evaluate(()=>{window.__refItemsFail=false;});
  await page.locator('#refRetry').click();
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>0,null,{timeout:5000});
  assert(await page.evaluate(()=>document.getElementById('refError').hidden),'重试成功后失败卡片收起');
  ok('空态与加载失败分离：失败卡片+原因+重试按钮，不冒充「还没有参考图」');

  // ===== ★过滤激活时取消星标：卡片就地移除（不重拉列表）=====
  await page.locator('#refStarOnly').check();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items');return c.length&&c[c.length-1].params.starred==='1';},null,{timeout:5000});
  await page.waitForFunction(()=>{const ids=[...document.querySelectorAll('#refGrid .ref-item')].map(x=>x.dataset.imageId);return ids.length===2&&ids.includes('102')&&ids.includes('104');},null,{timeout:5000});
  const itemsBefore=await page.evaluate(()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items').length);
  await page.locator('#refGrid .ref-item[data-image-id="102"] .ref-star').click();
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update');return c.length&&c[c.length-1].body.imageId===102&&c[c.length-1].body.starred===false;},null,{timeout:5000});
  await page.waitForFunction(()=>!document.querySelector('#refGrid .ref-item[data-image-id="102"]'),null,{timeout:5000});
  assert.equal(await page.evaluate(()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items').length),itemsBefore,'就地移除不得重拉列表');
  assert.equal(await page.evaluate(()=>document.querySelectorAll('#refGrid .ref-item').length),1,'列表只剩 104');
  assert.equal(await page.evaluate(()=>document.getElementById('refCount').textContent),'1 项','计数徽章同步');
  await page.locator('#refStarOnly').uncheck();
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>=3,null,{timeout:5000});
  ok('★过滤激活时取消星标：卡片就地移除、不重拉列表');

  // ===== 移动集合下拉恒驻「未分类」：列表无此名先 create（重名错忽略）再取 id =====
  await page.evaluate(()=>{const F=window.__refFixtures;F.collections=[{id:1,name:'角色参考',count:2}];F.dupCreate=false;});
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>document.querySelectorAll('#refCollections .ref-nav').length===2,null,{timeout:5000});   // 全部 + 角色参考
  await page.locator('#refGrid .ref-item[data-image-id="102"]').click();
  await page.waitForFunction(()=>{const s=[...document.querySelectorAll('#refMoveSel option')];return s.length===2&&s[1].value==='__unsorted__'&&s[1].textContent==='未分类';},null,{timeout:5000});
  await page.selectOption('#refMoveSel','__unsorted__');
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/collections'&&x.method==='POST');return c.length&&c[c.length-1].body.action==='create'&&c[c.length-1].body.name==='未分类';},null,{timeout:5000});
  await page.waitForFunction(()=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update');return c.length&&c[c.length-1].body.imageId===102&&c[c.length-1].body.collection_id===9;},null,{timeout:5000});
  ok('未分类恒驻（分支一）：列表无此名 → create 拿 id=9 → update 落集合');
  await page.evaluate(()=>{const F=window.__refFixtures;F.collections=[{id:1,name:'角色参考',count:2}];F.dupCreate=true;});
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>document.querySelectorAll('#refCollections .ref-nav').length===2,null,{timeout:5000});
  await page.locator('#refGrid .ref-item[data-image-id="777777"]').click();
  await page.waitForFunction(()=>{const s=[...document.querySelectorAll('#refMoveSel option')];return s.length===2&&s[1].value==='__unsorted__';},null,{timeout:5000});
  const updatesBeforeDup2=await page.evaluate(()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update').length);
  await page.selectOption('#refMoveSel','__unsorted__');
  await page.waitForFunction((n)=>{const c=window.fixtureRefCalls.filter(x=>x.path==='/api/reference/update');return c.length>n&&c[c.length-1].body.imageId===777777&&c[c.length-1].body.collection_id===9;},updatesBeforeDup2,{timeout:5000});
  ok('未分类恒驻（分支二）：create 重名错被忽略，重拉集合列表拿到 id 再 update');
  await page.evaluate(()=>{const F=window.__refFixtures;F.collections=[{id:1,name:'角色参考',count:2},{id:2,name:'未分类',count:2}];F.dupCreate=false;});
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>document.querySelectorAll('#refCollections .ref-nav').length===3,null,{timeout:5000});

  // ===== 「加载更多」loading 态禁连点 =====
  await page.evaluate(()=>{
    const F=window.__refFixtures;
    for(let i=0;i<105;i++)F.items=F.items.concat([{image_id:600+i,filename:'bulk_'+i+'.jpg',collection:'角色参考',base_model:'Pony',ratio:'2:3',width:832,height:1216,starred:0,has_meta:1,prompt:'bulk fixture item '+i,saved_at:'2026-01-0'+(1+i%9)+' 00:00:00',created_at:0,path:'D:/CFT/references/bulk/'+i+'.jpg'}]);
  });
  await page.locator('#refRefresh').click();
  await page.waitForFunction(()=>{const m=document.getElementById('refMore');return !m.hidden&&/已加载 100 \/ 109/.test(m.textContent);},null,{timeout:5000});
  await page.evaluate(()=>{window.__refDelay=350;});
  const p2count=()=>window.fixtureRefCalls.filter(x=>x.path==='/api/reference/items'&&x.params.page==='2').length;
  await page.locator('#refMore').click();
  await page.waitForFunction(()=>{const m=document.getElementById('refMore');return m.disabled&&m.textContent==='加载中…';},null,{timeout:5000});
  assert.equal(await page.evaluate(p2count),1,'第一击已发出唯一的 page=2 请求');
  await page.evaluate(()=>{const b=document.getElementById('refMore');b.disabled=false;b.click();});   // 绕过 disabled，专测 JS 在途守卫
  await page.waitForFunction(()=>document.querySelectorAll('#refGrid .ref-item').length>=109,null,{timeout:10000});
  assert.equal(await page.evaluate(p2count),1,'禁连点生效：page=2 只发了一次');
  await page.evaluate(()=>{window.__refDelay=0;});
  ok('「加载更多」loading 态禁连点（disabled + ref.loading 双保险）');

  // ===== 翻页失败：保留已加载内容，不清空网格，只出失败卡片 =====
  await page.locator('#refRefresh').click();                       // 回到第一页（100 / 109）
  await page.waitForFunction(()=>{const m=document.getElementById('refMore');return !m.hidden&&/已加载 100 \/ 109/.test(m.textContent);},null,{timeout:5000});
  await page.evaluate(()=>{window.__refItemsFail=true;});
  await page.locator('#refMore').click();                          // page=2 失败
  await page.waitForFunction(()=>!document.getElementById('refError').hidden,null,{timeout:5000});
  assert.equal(await page.evaluate(()=>document.querySelectorAll('#refGrid .ref-item').length),100,'翻页失败不清空已加载的 100 张');
  assert(await page.evaluate(()=>document.getElementById('refEmpty').hidden),'翻页失败不得冒充空态');
  await page.evaluate(()=>{window.__refItemsFail=false;});
  await page.locator('#refRetry').click();                         // 重试从第一页重拉
  await page.waitForFunction(()=>document.getElementById('refError').hidden,null,{timeout:5000});   // 重试成功才清错误（网格本就有 100 张，不能拿它当完成信号）
  assert.equal(await page.evaluate(()=>document.querySelectorAll('#refGrid .ref-item').length),100,'重试后回到第一页 100 张');
  await page.waitForFunction(()=>{const m=document.getElementById('refMore');return !m.hidden&&/已加载 100 \/ 109/.test(m.textContent);},null,{timeout:5000});
  ok('加载更多失败：已加载内容保留，失败走失败卡片，重试恢复');

  // ===== 导入弹层：并发提交 + 「停止」按钮（剩余行不再提交）=====
  await page.locator('#refImportBtn').click();
  await page.waitForFunction(()=>!document.getElementById('refImportDialog').hidden,null,{timeout:5000});
  const stopLines=[];for(let i=0;i<50;i++)stopLines.push(String(700+i));
  await page.fill('#refImportText',stopLines.join('\n'));
  await page.evaluate(()=>{window.__refDelay=300;});
  await page.locator('#refImportRun').click();
  await page.waitForFunction(()=>document.querySelectorAll('#refImportRows .ref-imp-row').length>0,null,{timeout:5000});   // 首批已落账
  await page.locator('#refImportStop').click();
  await page.waitForFunction(()=>/已停止：成功 \d+/.test(document.getElementById('refImportStat').textContent),null,{timeout:10000});
  const stopStat=await page.evaluate(()=>({
    stat:document.getElementById('refImportStat').textContent,
    saves:window.fixtureRefCalls.filter(x=>x.path==='/api/reference/save'&&Number(x.body.imageId)>=700).length,
    runDisabled:document.getElementById('refImportRun').disabled,
    stopHidden:document.getElementById('refImportStop').hidden,
  }));
  assert(stopStat.saves>=1&&stopStat.saves<50,'停止后剩余行不再提交（实际提交 '+stopStat.saves+'/50 行）');
  assert(stopStat.stat.includes('剩余')&&stopStat.stat.includes('行未提交'),'停止统计交代剩余行：'+stopStat.stat);
  assert.equal(stopStat.runDisabled,false,'停止后「开始导入」恢复可用');
  assert.equal(stopStat.stopHidden,true,'停止按钮收起');
  await page.evaluate(()=>{window.__refDelay=0;});
  await page.locator('#refImportClose').click();
  assert(await page.evaluate(()=>document.getElementById('refImportDialog').hidden),'停止完成后允许关弹层');
  ok('导入并发 3 行 + 停止按钮：剩余行未提交、统计交代剩余、按钮态复位');

  // ===== 导入成功行回显落点文件名；no_meta/英文报错映射中文并指路扩展徽章 =====
  await page.locator('#refImportBtn').click();
  await page.waitForFunction(()=>!document.getElementById('refImportDialog').hidden,null,{timeout:5000});
  await page.fill('#refImportText',['801','106','777','778'].join('\n'));
  await page.locator('#refImportRun').click();
  await page.waitForFunction(()=>/完成：成功 2 · 重复 0 · 失败 2/.test(document.getElementById('refImportStat').textContent),null,{timeout:5000});
  const imp2=await page.evaluate(()=>{
    const byId={};[...document.querySelectorAll('#refImportRows .ref-imp-row')].forEach(r=>{byId[r.querySelector('.ref-imp-id').textContent]=r.querySelector('.ref-imp-msg').textContent;});
    return byId;
  });
  assert(imp2['801'].includes('已保存')&&imp2['801'].includes('z.jpg'),'成功行回显落点文件名：'+imp2['801']);
  assert(imp2['106'].includes('扩展徽章')&&imp2['106'].includes('y.jpg'),'no_meta 成功行指路扩展徽章且回显文件名：'+imp2['106']);
  assert(imp2['777'].includes('扩展徽章'),'no_meta 失败行指路扩展徽章：'+imp2['777']);
  assert(imp2['778'].includes('桌面端处理失败')&&imp2['778'].includes('HTTP 500'),'结构化报错映射中文：'+imp2['778']);
  const mapped=await page.evaluate(()=>({net:refImportErrText('','Failed to fetch'),noMeta:refImportErrText('no_meta','')}));
  assert(mapped.net.includes('网络请求失败'),'英文网络错映射中文：'+mapped.net);
  assert(mapped.noMeta.includes('扩展徽章'),'reason=no_meta 映射指路文案：'+mapped.noMeta);
  await page.locator('#refImportClose').click();
  ok('导入文案：成功行回显文件名，no_meta/英文报错映射中文并指路扩展徽章');

  // ===== 按作者批量导入：空输入/坏作者/启动参数/进度/完成/停止 =====
  await page.locator('#refImportBtn').click();
  await page.waitForFunction(()=>!document.getElementById('refImportDialog').hidden,null,{timeout:5000});
  assert(await page.evaluate(()=>!!document.querySelector('#refAuthorInput')&&!!document.querySelector('#refAuthorRun')&&!!document.querySelector('#refAuthorNsfw')),'作者导入区块存在');
  await page.locator('#refAuthorRun').click();
  await page.waitForFunction(()=>document.getElementById('refAuthorStat').textContent==='请先填写作者主页链接或用户名',null,{timeout:5000});
  await page.fill('#refAuthorInput','https://example.com/user/bad');
  await page.locator('#refAuthorRun').click();
  await page.waitForFunction(()=>document.getElementById('refAuthorStat').textContent==='无法识别作者链接或用户名',null,{timeout:5000});
  await page.fill('#refAuthorInput','https://civitai.com/user/6vidit9');
  await page.selectOption('#refAuthorNsfw','safe');
  await page.fill('#refAuthorMax','5');
  await page.locator('#refAuthorRun').click();
  await page.waitForFunction(()=>window.__refFixtures.importCalls.some(c=>c.kind==='start'&&c.body.author==='https://civitai.com/user/6vidit9'),null,{timeout:5000});
  const authorStart=await page.evaluate(()=>window.__refFixtures.importCalls.find(c=>c.kind==='start'&&c.body.author==='https://civitai.com/user/6vidit9').body);
  assert.equal(authorStart.nsfw,'safe');
  assert.equal(authorStart.max_count,5);
  assert.equal(authorStart.collection,'');
  await page.waitForFunction(()=>/已保存 1 · 跳过 1 · 出错 0 · 已扫描 3（第 1 页）/.test(document.getElementById('refAuthorStat').textContent),null,{timeout:5000});
  const runningUi=await page.evaluate(()=>({runDisabled:document.getElementById('refAuthorRun').disabled,stopHidden:document.getElementById('refAuthorStop').hidden,space:document.getElementById('refAuthorSpace').textContent}));
  assert.equal(runningUi.runDisabled,true,'运行中禁用开始按钮');
  assert.equal(runningUi.stopHidden,false,'运行中显示停止按钮');
  assert(runningUi.space.includes('5.0 GB'),'显示磁盘剩余空间：'+runningUi.space);
  await page.evaluate(()=>{window.__refFixtures.importFinish=true;});
  await page.waitForFunction(()=>/完成：已保存 3 · 跳过 1 · 出错 0 · 无参数 1（共 2 页）/.test(document.getElementById('refAuthorStat').textContent),null,{timeout:8000});
  const doneUi=await page.evaluate(()=>({runDisabled:document.getElementById('refAuthorRun').disabled,stopHidden:document.getElementById('refAuthorStop').hidden}));
  assert.equal(doneUi.runDisabled,false,'完成后恢复开始按钮');
  assert.equal(doneUi.stopHidden,true,'完成后收起停止按钮');
  await page.locator('#refAuthorRun').click();
  await page.waitForFunction(()=>window.__refFixtures.importCalls.filter(c=>c.kind==='start').length>=3,null,{timeout:5000});
  await page.waitForFunction(()=>!document.getElementById('refAuthorStop').hidden,null,{timeout:5000});
  await page.locator('#refAuthorStop').click();
  await page.waitForFunction(()=>/已停止：已保存 1 · 跳过 1 · 出错 0/.test(document.getElementById('refAuthorStat').textContent),null,{timeout:8000});
  const cancelCall=await page.evaluate(()=>window.__refFixtures.importCalls.find(c=>c.kind==='cancel'));
  assert(cancelCall&&cancelCall.body.jobId==='job-9','停止请求带 jobId：'+JSON.stringify(cancelCall));
  await page.locator('#refImportClose').click();
  ok('按作者批量导入：空输入/坏作者/启动参数/进度/完成/停止全链路');

  // ===== 窗口模式（非 http/https）：refApi 与缩略图 URL 拼桥绝对地址 =====
  const bridge=await page.evaluate(()=>{
    const cap=[];
    const oldBase=refApiBase,oldFetch=window.fetch;
    refApiBase=()=>'http://127.0.0.1:47531';                       // 模拟 file:// 页面（location.protocol 不可伪造）
    window.fetch=(input)=>{cap.push(String(input));return Promise.resolve(new Response(JSON.stringify({ok:true}),{status:200,headers:{'Content-Type':'application/json'}}));};
    return refApi('/api/reference/check?imageId=1').then(()=>{
      window.fetch=oldFetch;refApiBase=oldBase;
      return {
        rpc:cap[0],
        httpBase:refBridgeBase('http:'),httpsBase:refBridgeBase('https:'),
        fileBase:refBridgeBase('file:'),aboutBase:refBridgeBase('about:'),
        thumbHttp:refThumbUrlIn('http:',101,512),thumbFile:refThumbUrlIn('file:',101,512),
        thumbLive:refThumbUrl(101,512),restored:refApiBase()===oldBase(),
      };
    });
  });
  assert.equal(bridge.httpBase,'','http 模式不加前缀');
  assert.equal(bridge.httpsBase,'','https 模式不加前缀');
  assert.equal(bridge.fileBase,'http://127.0.0.1:47531','file: 模式退 DEFAULT_PORT 47531');
  assert.equal(bridge.aboutBase,'http://127.0.0.1:47531','非 http/https 一律拼桥地址');
  assert.equal(bridge.thumbHttp,'/api/reference/thumbnail?imageId=101&w=512','浏览器模式缩略图仍走相对路径');
  assert.equal(bridge.thumbFile,'http://127.0.0.1:47531/api/reference/thumbnail?imageId=101&w=512','窗口模式缩略图拼桥绝对地址');
  assert.equal(bridge.thumbLive,'/api/reference/thumbnail?imageId=101&w=512','当前 http 页面的缩略图行为不变');
  assert.equal(bridge.rpc,'http://127.0.0.1:47531/api/reference/check?imageId=1','窗口模式 refApi 拼桥绝对地址');
  assert(bridge.restored,'refApiBase 注入点已还原');
  ok('窗口模式 URL：refBridgeBase/refThumbUrlIn/refApi 在 file:// 与 http 两形态各就各位');

  assert.equal(errors.length,0,'整个页面过程不允许前端异常：'+JSON.stringify(errors));
  ok('全程无前端异常');
  console.log('PASS '+passed+' reference page checks');
 }finally{await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;server.close();});
