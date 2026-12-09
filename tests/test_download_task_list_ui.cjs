/* Task list ordering, status sort, select-all and remove-completed; synthetic bridge only. */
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
    {id:'done-1',filename:'done.safetensors',status:'done',progress:100,downloaded:10,total:10,dest_dir:'D:/Demo/models'},
    {id:'down-1',filename:'downloading.safetensors',status:'downloading',progress:42,downloaded:4,total:10,dest_dir:'D:/Demo/models'},
    {id:'pending-1',filename:'pending.safetensors',status:'pending',progress:0,downloaded:0,total:10,dest_dir:'D:/Demo/models'},
    {id:'error-1',filename:'error.safetensors',status:'error',progress:7,downloaded:1,total:10,error:'HTTP 403',dest_dir:'D:/Demo/models'},
    {id:'paused-1',filename:'paused.safetensors',status:'paused',progress:20,downloaded:2,total:10,dest_dir:'D:/Demo/models'}
   ];
   const original=api.call.bind(api);
   api.call=async(method,...args)=>{
    if(method==='dl_action'&&args[0]==='remove_completed'){
     window.fixtureCalls.push({method,args});
     window.fixtureTasks=window.fixtureTasks.filter(t=>t.status!=='done');
     return true;
    }
    return original(method,...args);
   };
   window.confirmBox=async()=>true;
  });
  await page.waitForTimeout(200);
  assert.equal(await page.evaluate(()=>fixtureCalls.some(c=>c.method==='get_download_history')),false);
  await page.locator('#dlHistoryTab').click();
  await page.waitForFunction(()=>fixtureCalls.some(c=>c.method==='get_download_history'));
  const historyCalls = await page.evaluate(()=>fixtureCalls.filter(c=>c.method==='get_download_history').length);
  await page.waitForTimeout(1500);
  assert.equal(await page.evaluate(()=>fixtureCalls.filter(c=>c.method==='get_download_history').length),historyCalls);
  ok('队列页不预取下载历史，历史页打开后轮询不重拉');
  await page.locator('#dlQueueTab').click();
  await page.evaluate(()=>dlRefresh());
  await page.waitForFunction(()=>document.querySelectorAll('#dlTable tbody tr[data-task-id]').length===5);
  const order=()=>page.evaluate(()=>[...document.querySelectorAll('#dlTable tbody tr[data-task-id]')].map(r=>r.dataset.taskId));
  assert.deepEqual(await order(),['down-1','pending-1','paused-1','error-1','done-1']);
  assert.equal(await page.locator('#dlTable thead th[data-dl-sort=status]').getAttribute('aria-sort'),'ascending');
  ok('默认把进行中/等待中排前，已完成沉底');

  await page.locator('#dlTable thead th[data-dl-sort=status]').click();
  await page.waitForFunction(()=>document.querySelector('#dlTable thead th[data-dl-sort=status]').getAttribute('aria-sort')==='descending');
  assert.deepEqual(await order(),['done-1','error-1','paused-1','pending-1','down-1']);
  ok('点击状态表头切换为已完成优先');
  await page.locator('#dlTable thead th[data-dl-sort=status]').click();
  await page.waitForFunction(()=>document.querySelector('#dlTable thead th[data-dl-sort=status]').getAttribute('aria-sort')==='ascending');
  assert.deepEqual(await order(),['down-1','pending-1','paused-1','error-1','done-1']);
  ok('再次点击恢复活跃优先');

  await page.locator('#dlSelectAll').check();
  assert.equal(await page.locator('#dlTable tbody tr.sel-row').count(),5);
  assert.equal(await page.locator('#dlTable tbody .dl-task-check:checked').count(),5);
  assert.equal(await page.locator('#dlSelectAll').isChecked(),true);
  ok('表头全选勾选全部任务与行复选框');
  await page.locator('#dlSelectAll').uncheck();
  assert.equal(await page.locator('#dlTable tbody tr.sel-row').count(),0);
  assert.equal(await page.locator('#dlSelectAll').isChecked(),false);
  ok('表头取消全选清空选择');

  await page.locator('#dlTable tr[data-task-id=pending-1] .c-file').click();
  assert.equal(await page.locator('#dlTable tbody tr.sel-row').count(),1);
  assert.equal(await page.locator('#dlSelectAll').evaluate(e=>e.indeterminate),true);
  ok('部分选择显示半选状态');

  await page.locator('#dlRemoveCompleted').click();
  await page.waitForFunction(()=>!document.querySelector('#dlTable tr[data-task-id=done-1]'));
  assert.equal(await page.evaluate(()=>window.fixtureTasks.some(t=>t.status==='done')),false);
  assert.equal(await page.locator('#dlTable tbody tr[data-task-id]').count(),4);
  assert.deepEqual(await page.evaluate(()=>fixtureCalls.filter(c=>c.method==='dl_action').at(-1).args),['remove_completed',null,null]);
  assert.equal(await page.locator('#dlRemoveCompleted').isDisabled(),true);
  ok('移除已完成只移除完成任务并保留其它行');

  assert.deepEqual(errors,[]);
  console.log('PASS '+passed+' task-list checks');
 }finally{await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;server.close();});
