/* Model download-time filter, date/type grouping, pending/trialed badge UI. Synthetic rows only. */
const fs=require('node:fs'),http=require('node:http'),path=require('node:path'),assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_PATH||'playwright');
const root=path.resolve(__dirname,'..'),web=path.join(root,'web');
const source=fs.readFileSync(path.join(__dirname,'test_ui_preferences.cjs'),'utf8').replace(/\r\n/g,'\n');
const begin=source.indexOf('await page.addInitScript(')+'await page.addInitScript('.length,end=source.indexOf('\n    });\n    const url',begin)+6,init=eval('('+source.slice(begin,end)+')');
const server=http.createServer((req,res)=>{
 const url=new URL(req.url,'http://localhost'),p=path.resolve(web,'.'+decodeURIComponent(url.pathname==='/'?'/index.html':url.pathname));
 if(!p.startsWith(web+path.sep)){res.writeHead(403).end();return;}
 fs.readFile(p,(e,b)=>{if(e){res.writeHead(404).end();return;}res.setHeader('Content-Type',p.endsWith('.js')?'application/javascript':p.endsWith('.css')?'text/css':'text/html; charset=utf-8');res.end(b);});
});
let passed=0;function ok(s){console.log('OK '+s);passed++;}
(async()=>{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const browser=await chromium.launch({headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1920,height:1080}}),errors=[];page.on('pageerror',e=>errors.push(e.message));await page.addInitScript(init);
  await page.goto('http://127.0.0.1:'+server.address().port);await page.waitForFunction(()=>window.__ready);
  await page.evaluate(()=>{
   window.settingsHaveChanges=()=>false;switchPage('models');state.cfg.model_toolbar_locked=true;state.cfg.theme='dark_blue';document.documentElement.dataset.theme='dark_blue';state.cfg.ui_text_size='standard';applyUiAppearance();
   const now=new Date(),dayStart=new Date(now.getFullYear(),now.getMonth(),now.getDate()).getTime()/1000;
   const today=dayStart+3600,yest=dayStart-12*3600,d3=dayStart-2*86400+3600,old=1672531200;
   window.__timeTs={today,yest,d3,old};
   const mk=(name,type,base,stamp,src)=>({path:'D:/Demo/models/'+name+'.safetensors',name:name+'.safetensors',civitai_name:name,civitai_name_en:name,type,type_filter:type,base,ver:'v1',size:100*1048576,mtime:src==='mtime'?stamp:1,downloaded_at:stamp,downloaded_src:src,has_cover:false});
   state.models=[
    mk('TodayCkpt','Checkpoint','SDXL',today,'history'),
    mk('TodayLora','LORA','SDXL',today-60,'history'),
    mk('YestLora','LORA','SDXL',yest,'history'),
    mk('ThreeDayVae','VAE','SD1.5',d3,'mtime'),
    mk('OldLora','LORA','SD1.5',old,'mtime'),
   ];
   window.__timeRows=state.models.slice();
   const original=api.call.bind(api);api.call=async(method,...args)=>{
    if(method==='get_scan_rows')return JSON.stringify(window.__timeRows||[]);
    if(method==='get_scan_state')return {running:false,dirty:false,total:(window.__timeRows||[]).length};
    if(method==='scan_models')return {ok:true};
    if(method==='get_model_updates')return null;
    if(method==='trial_runs')return {ok:true,rows:[]};
    return original(method,...args);
   };
   state.mmView='list';state.mmSort={col:'name',rev:false};applyMmFilter();
  });
  const chooseFilter=async(id,value)=>{if(!await page.locator(id).isVisible())await page.locator('.ef-model-filter-popup>summary').click();await page.locator(id).selectOption(value);};
  // 今天：2 行，按类型分 2 组
  await chooseFilter('#mmTimeF','today');
  assert.deepEqual(await page.evaluate(()=>state.display.map(r=>r.name).sort()),['TodayCkpt.safetensors','TodayLora.safetensors']);
  await page.waitForFunction(()=>document.querySelectorAll('#mmTable tbody tr.mm-group-row').length===2);
  const headers=await page.locator('#mmTable tbody tr.mm-group-row').allTextContents();
  assert(headers.some(t=>t.includes('大模型')&&t.includes('今天')&&t.includes('1')));
  assert(headers.some(t=>t.includes('LoRA')&&t.includes('今天')));
  assert.equal(await page.locator('#mmTimeSummary').isVisible(),true);
  assert((await page.locator('#mmTimeSummary').textContent()).includes('2'));
  assert.equal(await page.locator('#mmTimeCustom').isVisible(),false);
  ok('今天下载筛选 + 表格按日期/类型分组 + 汇总条');
  // 列表时间列优先显示 downloaded_at
  await page.evaluate(({today})=>{const r=state.display.find(x=>x.name==='TodayCkpt.safetensors');r.mtime=100;r.downloaded_at=today;applyMmFilter();},await page.evaluate(()=>({today:window.__timeTs.today})));
  assert.equal(await page.locator('#mmTable tbody tr .c-time').first().textContent(),await page.evaluate(()=>fmtTime(window.__timeTs.today)));
  ok('列表下载时间列优先使用 downloaded_at 而非 mtime');
  // 昨天：1 行；近 3 天：4 行（含无历史回退 mtime 的 3 天前 VAE）
  await chooseFilter('#mmTimeF','yesterday');
  assert.deepEqual(await page.evaluate(()=>state.display.map(r=>r.name)),['YestLora.safetensors']);
  await chooseFilter('#mmTimeF','3d');
  assert.equal(await page.evaluate(()=>state.display.length),4);
  await page.waitForFunction(()=>document.querySelectorAll('#mmTable tbody tr.mm-group-row').length===4);
  ok('昨天 / 近 3 天范围筛选与多组排序');
  // 自定义日期（仅昨天）
  await chooseFilter('#mmTimeF','custom');
  assert.equal(await page.locator('#mmTimeCustom').isVisible(),true);
  const yestKey=await page.evaluate(()=>mmDateKeyOf(new Date(window.__timeTs.yest*1000)));
  await page.locator('#mmTimeFrom').fill(yestKey);await page.locator('#mmTimeFrom').dispatchEvent('change');
  await page.locator('#mmTimeTo').fill(yestKey);await page.locator('#mmTimeTo').dispatchEvent('change');
  assert.deepEqual(await page.evaluate(()=>state.display.map(r=>r.name)),['YestLora.safetensors']);
  ok('自定义起止日期筛选');
  // 瀑布流分组
  await chooseFilter('#mmTimeF','today');
  await page.locator('#mmViewMasonry').click();
  await page.waitForFunction(()=>{const r=document.querySelector('#mmMasonry');return r.dataset.rendering==='false'&&r.querySelectorAll('.ms-card').length===2&&r.querySelectorAll('.ms-group-header').length===2;});
  assert.equal(await page.locator('#mmMasonry .ms-group-header').count(),2);
  ok('瀑布流视图按日期/类型分组');
  // 待测徽标：时间筛选下今天行显示待测；点击切换已测并持久化
  await page.locator('#mmViewList').click();
  await page.waitForFunction(()=>state.mmView==='list'&&document.querySelectorAll('#mmTable tbody tr.mm-group-row').length===2);
  assert.equal(await page.locator('#mmTable .mm-trial-badge.pending').count(),2);
  await page.locator('#mmTable .mm-trial-badge.pending').first().click();
  await page.waitForFunction(()=>document.querySelectorAll('#mmTable .mm-trial-badge.done').length===1&&document.querySelectorAll('#mmTable .mm-trial-badge.pending').length===1);
  const marks=await page.evaluate(()=>JSON.parse(localStorage.getItem('cft-model-trial-marks-v1')||'{}'));
  assert.equal(Object.keys(marks).length,1);
  const storedKey=Object.keys(marks)[0];assert(storedKey.includes('todayckpt.safetensors'));
  ok('待测标记显示、点击切换已测并写入 localStorage');
  // 清除时间筛选：全部 5 行、无分组行；已测徽标保留，旧模型不显示待测，14 天内回退/历史模型显示待测
  await chooseFilter('#mmTimeF','');
  assert.equal(await page.evaluate(()=>state.display.length),5);
  assert.equal(await page.locator('#mmTable tbody tr.mm-group-row').count(),0);
  assert.equal(await page.locator('#mmTimeSummary').isVisible(),false);
  assert.equal(await page.locator('#mmTable .mm-trial-badge.done').count(),1);
  assert.equal(await page.locator('#mmTable tbody tr[data-path*="OldLora"] .mm-trial-badge').count(),0);
  assert.equal(await page.locator('#mmTable .mm-trial-badge.pending').count(),3);
  ok('清除筛选恢复全部模型，已测保留、旧模型不显示待测');
  // 公开标记 API 与筛选切换重置页码
  await page.evaluate(()=>{window.CFTModelTrial.markDone('D:/Demo/models/OldLora.safetensors');state.mmPage=5;});
  assert.equal(await page.evaluate(()=>window.CFTModelTrial.isDone('D:/Demo/models/OldLora.safetensors')),true);
  await chooseFilter('#mmTimeF','today');
  assert.equal(await page.evaluate(()=>state.mmPage),1);
  await page.evaluate(()=>window.CFTModelTrial.markPending('D:/Demo/models/OldLora.safetensors'));
  assert.equal(await page.evaluate(()=>window.CFTModelTrial.isDone('D:/Demo/models/OldLora.safetensors')),false);
  ok('CFTModelTrial 标记已测/改回待测，时间筛选变化重置页码');
  // 工作流试跑完成后自动回写已测标记
  await page.evaluate(()=>{
   const prev=api.call.bind(api);
   api.call=async(method,...args)=>{
    if(method==='trial_start')return {ok:true,id:'t-mark',dir:'D:/app/trial_runs/t-mark',devices:['GPU 0']};
    if(method==='trial_status')return {ok:true,running:false,record:{id:'t-mark',status:'done',stage:'done',error:'',model:'D:/Demo/models/OldLora.safetensors',params:{a:{seed:1,steps:20,cfg:7,lora_strength:1},b:{seed:2,steps:20,cfg:7,lora_strength:0.6}},shared:{checkpoint:'sdxl.safetensors',lora_name:'OldLora'},images:{}}};
    if(method==='trial_image')return {ok:true,dataUri:''};
    return prev(method,...args);
   };
   window.CFTWorkflowTrial.open('D:/Demo/models/OldLora.safetensors');
  });
  await page.waitForSelector('.workflow-trial');
  await page.fill('[data-wt="checkpoint"]','sdxl.safetensors');
  await page.click('[data-wt="start"]');
  await page.waitForFunction(()=>window.CFTModelTrial.isDone('D:/Demo/models/OldLora.safetensors'),null,{timeout:8000});
  await page.locator('[data-wt="close"]').click();
  await chooseFilter('#mmTimeF','');
  assert.equal(await page.locator('#mmTable tbody tr[data-path*="OldLora"] .mm-trial-badge.done').count(),1);
  ok('工作流试跑完成自动回写已测标记并刷新卡片徽标');
  await page.setViewportSize({width:420,height:850});await page.waitForTimeout(120);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  ok('窄窗口模型列表无横向溢出');
  assert.equal(errors.length,0,JSON.stringify(errors));ok('无前端异常');
  console.log('PASS '+passed+' model time filter checks');
 }finally{await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;server.close();});