/* Download manager filters, categorized bulk actions and history cross-page selection; synthetic bridge only. */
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
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const browser=await chromium.launch({headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1600,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.stack||e.message));
  await page.addInitScript(init);
  await page.goto('http://127.0.0.1:'+server.address().port);
  await page.waitForFunction(()=>window.__ready);
  await page.evaluate(()=>{
   state.cfg.theme='dark_blue';document.documentElement.dataset.theme='dark_blue';applyUiAppearance();switchPage('dlmanager');
   window.fixtureTasks=[
    {id:'paid-1',filename:'paid.safetensors',status:'error',progress:3,downloaded:1,total:10,error:'HTTP 403: 需付费/未解锁',error_category:'restricted',error_label:'下载受限',retryable:false,dest_dir:'D:/Demo/models',batch_id:'batch-a'},
    {id:'rate-1',filename:'rate1.safetensors',status:'error',progress:5,downloaded:1,total:10,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models',batch_id:'batch-a'},
    {id:'rate-2',filename:'rate2.safetensors',status:'error',progress:5,downloaded:1,total:10,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models',batch_id:'batch-b'},
    {id:'rate-3',filename:'rate3.safetensors',status:'error',progress:5,downloaded:1,total:10,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models',batch_id:'batch-b'},
    {id:'rate-4',filename:'rate4.safetensors',status:'error',progress:5,downloaded:1,total:10,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models',batch_id:'batch-b'},
    {id:'done-1',filename:'done.safetensors',status:'done',progress:100,downloaded:10,total:10,dest_dir:'D:/Demo/models',batch_id:'batch-b'}
   ];
   window.fixtureHistory=[
    {id:'h-paid',filename:'paid_old.safetensors',modelName:'付费模型',status:'error',total:10,finished_at:1791000001,error:'HTTP 403: 需付费/未解锁',error_category:'restricted',error_label:'下载受限',retryable:false,dest_dir:'D:/Demo/models'},
    {id:'h-rate-1',filename:'rate_old1.safetensors',modelName:'限流1',status:'error',total:10,finished_at:1791000002,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models'},
    {id:'h-rate-2',filename:'rate_old2.safetensors',modelName:'限流2',status:'error',total:10,finished_at:1791000003,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models'},
    {id:'h-rate-3',filename:'rate_old3.safetensors',modelName:'限流3',status:'error',total:10,finished_at:1791000004,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models'},
    {id:'h-rate-4',filename:'rate_old4.safetensors',modelName:'限流4',status:'error',total:10,finished_at:1791000005,error:'HTTP 429: Too Many Requests',error_category:'http_429',error_label:'限流（HTTP 429）',retryable:true,dest_dir:'D:/Demo/models'},
    {id:'h-done',filename:'ok_old.safetensors',modelName:'完成模型',status:'done',total:10,finished_at:1791000006,error:'',error_category:'',error_label:'',retryable:false,dest_dir:'D:/Demo/models'}
   ];
   const matches=(r,status,category)=>{
    if(status&&status!=='all'&&r.status!==status)return false;
    if(category==='retryable')return !!r.retryable;
    if(category&&r.error_category!==category)return false;
    return true;
   };
   window.__histQuery={status:'',category:'',q:''};
   window.__historyPageLimit=2;
   const original=api.call.bind(api);
   api.call=async(method,...args)=>{
    if(method==='dl_action'){
     window.fixtureCalls.push({method,args});
     const ids=args[2]||[];
     if(args[0]==='remove'){
      window.fixtureTasks=window.fixtureTasks.filter(t=>!ids.includes(t.id));
      return {ok:true,action:'remove',requested:ids.length,changed:ids.length,skipped:0,failed:0,items:ids.map(id=>({id,ok:true})),staggered:false,stagger_seconds:0,delayed:0};
     }
     if(args[0]==='retry'){
      return {ok:true,action:'retry',requested:ids.length,changed:ids.length,skipped:0,failed:0,items:ids.map((id,i)=>({id,ok:true,delay_s:i<2?0:2})),staggered:ids.length>3,stagger_seconds:2,delayed:Math.max(0,ids.length-2)};
     }
     if(args[0]==='archive'){
      window.fixtureTasks=window.fixtureTasks.filter(t=>!ids.includes(t.id));
      return {ok:true,action:'archive',requested:ids.length,changed:ids.length,skipped:0,failed:0,items:ids.map(id=>({id,ok:true})),staggered:false,stagger_seconds:0,delayed:0};
     }
     return {ok:true,action:args[0],requested:ids.length,changed:ids.length,skipped:0,failed:0,items:[],staggered:false,stagger_seconds:0,delayed:0};
    }
    if(method==='get_download_history'){
     window.fixtureCalls.push({method,args});
     const query=String(args[2]||'').toLowerCase(),status=args[4]||'',category=args[6]||'';
     window.__histQuery={q:query,status,category};
     const filtered=window.fixtureHistory.filter(r=>matches(r,status,category)&&(!query||JSON.stringify(r).toLowerCase().includes(query)));
     const pageNo=Number(args[0]||1),size=Number(args[1]||100);
     const items=filtered.slice((pageNo-1)*size,(pageNo-1)*size+size);
     return {items,total:filtered.length,all_total:window.fixtureHistory.length,page:pageNo,page_size:size,pages:Math.max(1,Math.ceil(filtered.length/size)),paged:true,error:'',status,category};
    }
    if(method==='get_download_history_ids'){
     window.fixtureCalls.push({method,args});
     const query=String(args[0]||'').toLowerCase(),status=args[1]||'',category=args[2]||'',limit=Number(args[3]||200);
     const filtered=window.fixtureHistory.filter(r=>matches(r,status,category)&&(!query||JSON.stringify(r).toLowerCase().includes(query)));
     const ids=filtered.slice(0,limit).map(r=>r.id);
     return {ok:true,ids,total:filtered.length,all_total:window.fixtureHistory.length,truncated:filtered.length>ids.length,limit};
    }
    if(method==='history_retry_many'){
     window.fixtureCalls.push({method,args});
     const ids=args[0]||[];
     return {ok:ids.length>0,queued:ids.length,failed:0,skipped:0,items:ids.map(id=>({id,ok:true,msg:'已加入队列'}))};
    }
    if(method==='remove_download_history'){
     window.fixtureCalls.push({method,args});
     const ids=Array.isArray(args[1])?args[1]:[];
     window.fixtureHistory=window.fixtureHistory.filter(r=>!ids.includes(r.id));
     return {ok:true,removed:ids,missing:[],skipped:[],assets_removed:0,tasks_removed:[],msg:'已清理 '+ids.length+' 条历史记录（模型文件保留）'};
    }
    return original(method,...args);
   };
  });
  await page.waitForFunction(()=>document.querySelectorAll('#dlTable tbody tr[data-task-id]').length===6);
  const visibleIds=()=>page.evaluate(()=>[...document.querySelectorAll('#dlTable tbody tr[data-task-id]:not(.dl-row-hidden)')].map(r=>r.dataset.taskId));
  const lastAction=()=>page.evaluate(()=>window.fixtureCalls.filter(c=>c.method==='dl_action').at(-1)?.args);

  await page.locator('#dlQueueStatusFilter').selectOption('error');
  assert.deepEqual(await visibleIds(),['paid-1','rate-1','rate-2','rate-3','rate-4']);
  await page.locator('#dlQueueErrorCategoryFilter').selectOption('restricted');
  assert.deepEqual(await visibleIds(),['paid-1']);
  assert((await page.locator('#dlQueueFilteredCount').innerText()).includes('1'));
  await page.locator('#dlSelectAll').check();
  assert.equal(await page.locator('#dlTable tbody tr.sel-row').count(),1);
  ok('队列按失败类别筛选后全选只选中可见的付费受限任务');

  await page.locator('#dlRemoveSel').click();
  await page.locator('#cfOk').click();
  await page.waitForFunction(()=>!document.querySelector('#dlTable tr[data-task-id=paid-1]'));
  assert.deepEqual(await lastAction(),['remove',null,['paid-1']]);
  assert.equal(await page.evaluate(()=>window.fixtureTasks.some(t=>t.id==='paid-1')),false);
  assert.equal(await page.locator('#dlBulkResult').isVisible(),true);
  ok('按类别移除付费受限任务只提交对应任务 ID 并显示批量回执');

  await page.locator('#dlQueueFilterReset').click();
  assert.equal((await visibleIds()).length,5);
  await page.locator('#dlQueueStatusFilter').selectOption('error');
  await page.locator('#dlQueueErrorCategoryFilter').selectOption('retryable');
  assert.deepEqual(await visibleIds(),['rate-1','rate-2','rate-3','rate-4']);
  await page.locator('#dlSelectAll').check();
  assert.equal(await page.locator('#dlTable tbody tr.sel-row').count(),4);
  await page.locator('#dlRetrySel').click();
  await page.waitForFunction(()=>window.fixtureCalls.filter(c=>c.method==='dl_action'&&c.args[0]==='retry').length>0);
  assert.deepEqual(await lastAction(),['retry',null,['rate-1','rate-2','rate-3','rate-4']]);
  assert((await page.locator('#dlBulkResult').innerText()).includes('分批重试'));
  assert((await page.locator('#dlBulkResult').innerText()).includes('4 项'));
  ok('429 可重试筛选后批量重试提交全部 ID 并显示分批放行回执');

  await page.locator('#dlQueueFilterReset').click();
  await page.locator('#dlQueueStatusFilter').selectOption('done');
  await page.locator('#dlSelectAll').check();
  await page.locator('#dlArchiveSel').click();
  await page.locator('#cfOk').click();
  await page.waitForFunction(()=>!document.querySelector('#dlTable tr[data-task-id=done-1]'));
  assert.deepEqual(await lastAction(),['archive',null,['done-1']]);
  ok('已完成任务可单独勾选后移入历史并保留模型');

  // 历史页：筛选、跨页全选、批量重试/删除。
  await page.locator('#dlHistoryTab').click();
  await page.waitForFunction(()=>document.querySelectorAll('#dlHistoryTable tbody tr[data-history-id]').length===6);
  await page.locator('#dlHistoryStatusFilter').selectOption('error');
  await page.locator('#dlHistoryCategoryFilter').selectOption('restricted');
  await page.waitForFunction(()=>document.querySelectorAll('#dlHistoryTable tbody tr[data-history-id]').length===1);
  assert.equal(await page.locator('#dlHistoryTable tbody tr[data-history-id]').getAttribute('data-history-id'),'h-paid');
  await page.locator('#dlHistoryTable tbody .history-select-wrap input').check();
  assert((await page.locator('#dlHistorySelectedCount').innerText()).includes('1'));
  await page.locator('#dlHistoryDeleteSelected').click();
  await page.locator('#cfOk').click();
  await page.waitForFunction(()=>window.fixtureCalls.filter(c=>c.method==='remove_download_history').length===1);
  assert.deepEqual(await page.evaluate(()=>window.fixtureCalls.filter(c=>c.method==='remove_download_history').at(-1).args),[null,['h-paid'],false,false]);
  assert((await page.locator('#dlHistoryBulkResult').innerText()).includes('已删除 1 条历史记录'));
  assert.equal(await page.evaluate(()=>window.fixtureHistory.some(r=>r.id==='h-paid')),false);
  ok('历史按失败类别筛选后删除所选只删除记录 ID');

  // 模拟当前页只返回 2 条，跨页全选能拿到 4 条全部匹配 ID。
  await page.evaluate(()=>{const orig=api.call.bind(api);api.call=async(method,...args)=>{if(method==='get_download_history'&&args[4]==='error'&&args[6]==='retryable'){const out=await orig(method,...args);out.items=out.items.slice(0,2);return out;}return orig(method,...args);};});
  await page.locator('#dlHistoryStatusFilter').selectOption('all');
  await page.locator('#dlHistoryCategoryFilter').selectOption('');
  await page.locator('#dlHistoryStatusFilter').selectOption('error');
  await page.locator('#dlHistoryCategoryFilter').selectOption('retryable');
  await page.waitForFunction(()=>document.querySelectorAll('#dlHistoryTable tbody tr[data-history-id]').length===2);
  assert.equal(await page.locator('#dlHistorySelectAll').isChecked(),false);
  await page.locator('#dlHistorySelectAllMatching').click();
  await page.waitForFunction(()=>window.fixtureCalls.some(c=>c.method==='get_download_history_ids'));
  await page.waitForFunction(()=>document.querySelector('#dlHistorySelectedCount').textContent.includes('4'));
  assert.equal(await page.locator('#dlHistoryTable tbody .history-select-wrap input:checked').count(),2);
  await page.locator('#dlHistoryRetrySelected').click();
  await page.waitForFunction(()=>window.fixtureCalls.some(c=>c.method==='history_retry_many'));
  const retried=await page.evaluate(()=>window.fixtureCalls.filter(c=>c.method==='history_retry_many').at(-1).args[0]);
  assert.deepEqual(retried,['h-rate-1','h-rate-2','h-rate-3','h-rate-4']);
  assert((await page.locator('#dlHistoryBulkResult').innerText()).includes('4'));
  ok('历史全选筛选结果跨页收集全部匹配 ID 并批量重试');

  await page.locator('#dlHistorySelectAllMatching').click();
  await page.waitForFunction(()=>document.querySelector('#dlHistorySelectedCount').textContent.includes('4'));
  await page.locator('#dlHistoryDeleteSelected').click();
  await page.locator('#cfOk').click();
  await page.waitForFunction(()=>window.fixtureCalls.filter(c=>c.method==='remove_download_history').length===2);
  const deleted=await page.evaluate(()=>window.fixtureCalls.filter(c=>c.method==='remove_download_history').at(-1).args[1]);
  assert.deepEqual(deleted,['h-rate-1','h-rate-2','h-rate-3','h-rate-4']);
  ok('历史跨页选择删除提交全部选中 ID，包括当前页之外的记录');

  // Endfield 主题的选择工具复用同一筛选/选择状态。
  await page.evaluate(()=>{state.cfg.theme='dark_endfield';document.documentElement.dataset.theme='dark_endfield';applyUiAppearance();switchPage('dlmanager');document.querySelector('#dlQueueTab').click();});
  await page.waitForTimeout(250);
  assert.equal(await page.locator('#dlQueueFilters').isVisible(),true);
  assert.equal(await page.locator('[data-dl-selection=retryable]').isVisible(),true);
  await page.locator('#dlQueueErrorCategoryFilter').selectOption('');
  await page.locator('#dlQueueStatusFilter').selectOption('error');
  await page.locator('#dlQueueErrorCategoryFilter').selectOption('retryable');
  await page.evaluate(()=>dlRefresh());
  await page.waitForFunction(()=>document.querySelectorAll('#dlTable tbody tr[data-task-id]:not(.dl-row-hidden)').length===4);
  await page.locator('[data-dl-selection=retryable]').click();
  assert.equal(await page.locator('#dlTable tbody tr.sel-row').count(),4);
  ok('终末地主题保留筛选条并可用「选可重试」选中可见可重试任务');

  assert.deepEqual(errors,[]);
  console.log('PASS '+passed+' download manager checks');
 }finally{await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;server.close();});