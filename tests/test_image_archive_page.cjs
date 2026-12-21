/* 图片归档页真实 Chromium 回归：导航入口、保存路径、卡片、搜索、打开/定位、
   空态/未配置态、窄窗口无横向溢出。后端由 mock pywebview 替代，数据形状按
   webui.archive_images_list 冻结契约。 */
const fs=require('node:fs'),http=require('node:http'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_PATH||'playwright');
const root=path.resolve(__dirname,'..'),web=path.join(root,'web');
const source=fs.readFileSync(path.join(__dirname,'test_ui_preferences.cjs'),'utf8').replace(/\r\n/g,'\n');
const begin=source.indexOf('await page.addInitScript(')+'await page.addInitScript('.length,
      end=source.indexOf('\n    });\n    const url',begin)+6,init=eval('('+source.slice(begin,end)+')');
// 真实可见的 SVG 占位图，确保截图与加载失败分支可区分。
const GIF='data:image/svg+xml;utf8,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#334155"/><stop offset="1" stop-color="#0ea5e9"/></linearGradient></defs><rect width="800" height="600" fill="url(#g)"/><circle cx="580" cy="180" r="90" fill="#fef08a" opacity=".75"/></svg>');
const server=http.createServer((req,res)=>{
  const url=new URL(req.url,'http://localhost');
  const p=path.resolve(web,'.'+decodeURIComponent(url.pathname==='/'?'/index.html':url.pathname));
  if(!p.startsWith(web+path.sep)){res.writeHead(403).end();return;}
  fs.readFile(p,(e,b)=>{if(e){res.writeHead(404).end();return;}
    res.setHeader('Content-Type',p.endsWith('.js')?'application/javascript':p.endsWith('.css')?'text/css':p.endsWith('.svg')?'image/svg+xml':'text/html; charset=utf-8');res.end(b);});
});
let passed=0;function ok(s){console.log('OK '+s);passed++;}
(async()=>{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const browser=await chromium.launch({headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1360,height:900}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(init);
  await page.addInitScript((GIF) => {
    const base=window.pywebview.api;
    window.fixtureArchive={
      configured:true, empty:false, dir:'D:\\C站\\Images', calls:[],
      items:[
        {id:'101',name:'civitai_image_101.jpg',path:'D:\\C站\\Images\\civitai_image_101.jpg',ext:'jpg',kind:'image',bytes:2048000,saved_at:1797858020,
         title:'Silver cat portrait',prompt:'masterpiece, silver cat, moonlight',has_meta:true,base_model:'Pony',username:'artist',width:1024,height:1280,model_id:'777',version_id:'888',
         page_url:'https://civitai.red/images/101',url_local:GIF,url_http:'/api/media?p=one'},
        {id:'102',name:'civitai_image_102.mp4',path:'D:\\C站\\Images\\civitai_image_102.mp4',ext:'mp4',kind:'video',bytes:4096000,saved_at:1797857020,
         title:'',prompt:'',has_meta:false,base_model:'',username:'',width:0,height:0,model_id:'',version_id:'',
         page_url:'https://civitai.red/images/102',url_local:'',url_http:'/api/media?p=two'},
        {id:'103',name:'civitai_image_103.png',path:'D:\\C站\\Images\\civitai_image_103.png',ext:'png',kind:'image',bytes:512000,saved_at:1797856020,
         title:'Third image',prompt:'',has_meta:false,base_model:'',username:'',width:0,height:0,model_id:'',version_id:'',
         page_url:'https://civitai.red/images/103',url_local:GIF,url_http:'/api/media?p=three'},
      ],
    };
    window.pywebview.api=new Proxy({},{get:(_,method)=>async(...args)=>{
      const F=window.fixtureArchive;
      if(method==='archive_images_list'){
        F.calls.push({method,args});
        if(!F.configured)return {ok:true,configured:false,exists:false,dir:'',items:[],total:0,truncated:false};
        const all=F.empty?[]:F.items, q=String(args[0]||'').toLowerCase();
        const rows=q?all.filter(it=>[it.name,it.title,it.prompt,it.id,it.base_model,it.model_id].join(' ').toLowerCase().includes(q)):all.slice();
        return {ok:true,configured:true,exists:true,dir:F.dir,items:rows,total:rows.length,truncated:false};
      }
      if(method==='archive_images_open_dir'){F.calls.push({method});return {ok:true,path:F.dir};}
      if(method==='open_url'||method==='open_in_folder'){F.calls.push({method,args});return method==='open_in_folder'?{ok:true}:true;}
      return base[method](...args);
    }});
  }, GIF);
  await page.goto('http://127.0.0.1:'+server.address().port+'/');
  await page.locator('#navTabs').waitFor();
  const nav=page.locator('#navTabs [data-page="images"]');
  assert.equal((await nav.textContent()).trim(),'图片归档'); ok('导航栏出现“图片归档”入口');
  await nav.click();
  await page.locator('#page-images.active .ia-card').first().waitFor();
  assert.equal(await page.locator('.ia-card').count(),3); ok('图片归档页渲染 3 张媒体卡片');
  const pathText=await page.locator('#iaPath').textContent();
  assert.ok(pathText.includes('保存位置：D:\\C站\\Images')); ok('页面显著展示真实归档路径');
  assert.equal((await page.locator('#iaCount').textContent()).trim(),'已归档：3');
  assert.equal(await page.locator('.ia-card').first().locator('.ia-name').textContent(),'civitai_image_101.jpg');
  assert.ok((await page.locator('.ia-card').first().locator('.ia-prompt').textContent()).includes('silver cat'));
  const videoCard=page.locator('.ia-card').nth(1);
  assert.equal(await videoCard.locator('.ia-kind').textContent(),'视频');
  assert.equal(await videoCard.locator('.ia-play').count(),1);
  assert.equal((await page.locator('.ia-card').nth(2).locator('.ia-prompt').textContent()).trim(),'无生成数据');
  ok('卡片展示文件名、提示词、视频标记与无元数据占位');

  const imgCard=page.locator('.ia-card').first();
  await imgCard.locator('[data-ia-action="open"]').last().click();
  await page.waitForFunction(()=>window.fixtureArchive.calls.some(c=>c.method==='open_url'));
  assert.equal((await page.evaluate(()=>window.fixtureArchive.calls.filter(c=>c.method==='open_url').at(-1))).args[0],'D:\\C站\\Images\\civitai_image_101.jpg');
  await imgCard.locator('[data-ia-action="reveal"]').click();
  await page.waitForFunction(()=>window.fixtureArchive.calls.some(c=>c.method==='open_in_folder'));
  assert.equal((await page.evaluate(()=>window.fixtureArchive.calls.filter(c=>c.method==='open_in_folder').at(-1))).args[0],'D:\\C站\\Images\\civitai_image_101.jpg');
  await page.locator('#iaOpenDir').click();
  await page.waitForFunction(()=>window.fixtureArchive.calls.some(c=>c.method==='archive_images_open_dir'));
  ok('打开图片 / 在文件夹中显示 / 打开归档目录均调用正确接口');

  await page.locator('#iaSearch').fill('cat');
  await page.waitForFunction(()=>document.querySelectorAll('.ia-card').length===1);
  assert.equal((await page.locator('.ia-card .ia-name').textContent()).trim(),'civitai_image_101.jpg');
  assert.equal((await page.locator('#iaCount').textContent()).trim(),'已归档：1');
  await page.locator('#iaSearch').fill('');
  await page.waitForFunction(()=>document.querySelectorAll('.ia-card').length===3);
  ok('搜索按提示词/标题/文件名过滤并回写计数');

  await page.screenshot({path:path.join(root,'.test_tmp','image-archive-dark.png'),fullPage:true});
  await page.evaluate(()=>{document.documentElement.dataset.theme='light';});
  await page.waitForTimeout(120);
  await page.screenshot({path:path.join(root,'.test_tmp','image-archive-light.png'),fullPage:true});
  await page.evaluate(()=>{document.documentElement.dataset.theme='dark_graphite';});

  await page.setViewportSize({width:420,height:900});
  await page.waitForTimeout(120);
  const narrow=await page.evaluate(()=>({scrollW:document.documentElement.scrollWidth,innerW:window.innerWidth,cards:document.querySelectorAll('.ia-card').length}));
  assert.ok(narrow.scrollW<=narrow.innerW+1,'窄窗口不应横向溢出: '+JSON.stringify(narrow));
  await page.screenshot({path:path.join(root,'.test_tmp','image-archive-narrow.png'),fullPage:true});
  await page.setViewportSize({width:1360,height:900});
  ok('亮暗主题与 420px 窄窗口无横向溢出');

  await page.evaluate(()=>{window.fixtureArchive.empty=true;});
  await page.locator('#iaRefresh').click();
  await page.waitForFunction(()=>!document.getElementById('iaEmpty').hidden && document.querySelectorAll('.ia-card').length===0);
  assert.ok((await page.locator('#iaEmpty').textContent()).includes('还没有归档的图片'));
  await page.evaluate(()=>{window.fixtureArchive.empty=false;window.fixtureArchive.configured=false;});
  await page.locator('#iaRefresh').click();
  await page.waitForFunction(()=>document.getElementById('iaPath').textContent.includes('尚未配置归档目录'));
  ok('空态与未配置归档目录态均正确提示');

  assert.deepEqual(errors,[],'页面不应有未捕获异常: '+errors.join('; '));
  ok('图片归档页无页面异常');
  console.log('PASS '+passed+' checks');
 } finally { await browser.close(); server.close(); }
})().catch(e=>{console.error(e);process.exit(1);});