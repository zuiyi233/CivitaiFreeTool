const {chromium}=require(process.env.PLAYWRIGHT_PATH),server=require('../scripts/preview_endfield_settings.cjs'),assert=require('node:assert/strict');
(async()=>{await new Promise(r=>server.listen(0,'127.0.0.1',r));const browser=await chromium.launch();try{
const page=await browser.newPage({viewport:{width:1280,height:850}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.goto('http://127.0.0.1:'+server.address().port);await page.waitForFunction(()=>window.__ready);
await page.evaluate(()=>{state.cfg.api_key='test-key';refreshApiKeyGates();window.__repairPostCalls=[];const old=api.call.bind(api);api.call=async(n,...a)=>{
 if(n==='get_tasks')return[{id:'tpost',filename:'broken.safetensors',status:'done',progress:100,dest_dir:'D:/models',total:10,downloaded:10,postprocess_errors:[{stage:'metadata',error:'boom'}]}];
 if(n==='repair_download_postprocess'){window.__repairPostCalls.push(a);return{ok:true,msg:'已开始重跑收尾'};}
 return old(n,...a);};switchPage('dlmanager');dlRefresh();});
await page.waitForSelector('[data-repair-postprocess="tpost"]');
assert.equal(await page.locator('[data-repair-postprocess="tpost"]').count(),1,'收尾失败行提供重跑入口');
await page.locator('[data-repair-postprocess="tpost"]').click();
await page.waitForFunction(()=>window.__repairPostCalls.length===1);
assert.deepEqual(await page.evaluate(()=>window.__repairPostCalls[0]),['tpost']);
assert((await page.locator('#dlTable').innerText()).includes('收尾未完成'),'失败原因仍可见');
assert.equal((await page.locator('[data-repair-postprocess="tpost"]').count()),1,'重跑后轮询仍可再次操作');
assert.deepEqual(errors,[]);
console.log('PASS 下载收尾失败可从任务行重跑，不新增后端接口');
}finally{await browser.close();server.close();}})().catch(e=>{console.error(e);process.exitCode=1;server.close();});
