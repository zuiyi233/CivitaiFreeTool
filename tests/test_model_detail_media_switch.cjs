const assert=require('node:assert/strict');
const {chromium}=require(process.env.PLAYWRIGHT_PATH),server=require('../scripts/preview_endfield_settings.cjs');
(async()=>{await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const browser=await chromium.launch();try{
 const page=await browser.newPage({viewport:{width:1600,height:1000}}),errors=[];page.on('pageerror',error=>errors.push(error.message));
 await page.goto('http://127.0.0.1:'+server.address().port+'/?models=grid');await page.waitForSelector('.ms-card');
 await page.evaluate(()=>{
  const row=state.display[0],pixel='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j0x0AAAAASUVORK5CYII=';
  window.mediaDetailPath=row.path;
  window.mediaCovers=[{type:'video',url:'data:video/mp4;base64,AAAA',poster:'data:image/png;base64,'+pixel},{type:'image',url:'data:image/png;base64,'+pixel}];
  const original=api.call.bind(api);api.call=async(method,...args)=>method==='get_model_detail'?JSON.stringify({ok:true,...row,covers:mediaCovers,info:{name:row.civitai_name||row.name,type:row.type,baseModel:row.base,version:{name:row.ver||'v1'},creator:{username:row.author||'fixture'},trainedWords:[],description:'隔离媒体切换 fixture'}}):original(method,...args);
 });
 await page.evaluate(()=>showModelDetail(mediaDetailPath,'',{full:true}));await page.waitForSelector('.model-dossier-image-nav.next');
 assert.equal(await page.locator('#dMain').evaluate(el=>el.tagName),'VIDEO');
 await page.locator('.model-dossier-image-nav.next').click();await page.waitForFunction(()=>document.querySelector('#dMain')?.tagName==='IMG');
 assert.match(await page.locator('#dMain').getAttribute('src'),/^data:image\/png;base64,/);
 await page.locator('.model-dossier-image-nav.previous').click();await page.waitForFunction(()=>document.querySelector('#dMain')?.tagName==='VIDEO');
 assert.match(await page.locator('#dMain').getAttribute('src'),/^data:video\/mp4;base64,/);
 await page.evaluate(()=>document.querySelector('#detailPanel').selectDetailImage(1));await page.waitForFunction(()=>document.querySelector('#dMain')?.tagName==='IMG');
 assert.deepEqual(errors,[]);console.log('PASS full detail switches video ↔ image in both directions without stale media nodes');
}finally{await browser.close();await new Promise(resolve=>server.close(resolve));}})().catch(error=>{console.error(error);process.exitCode=1;});
