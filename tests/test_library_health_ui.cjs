/* 模型库体检面板：合成桥，不读真实目录、不碰用户文件。 */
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
let passed=0;const ok=s=>{console.log('OK '+s);passed++;};
(async()=>{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const browser=await chromium.launch({headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1600,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(init);
  await page.goto('http://127.0.0.1:'+server.address().port);await page.waitForFunction(()=>window.__ready);
  await page.evaluate(()=>{
   switchPage('models');
   const original=api.call.bind(api);let cleaned=false;window.__healthCalls=[];
   const report=()=>({ok:true,models:12,counts:{missing_cover:3,orphan_sidecar:2,orphan_cover:1,broken_root:1,stale_cover_index:cleaned?0:4},missing_cover:['D:/m/a.safetensors'],orphan_sidecar:['D:/m/ghost.civitai.info'],orphan_cover:['D:/m/ghost.preview.png'],broken_root:['E:/gone'],stale_cover_index:cleaned?[]:[{model:'d:/m/b.safetensors',cover:'d:/m/gone.png'}],cleaned:cleaned?4:0});
   api.call=async(method,...args)=>{
    if(method==='mm_health_scan'){window.__healthCalls.push(args[0]);if(args[0]===false)cleaned=true;return JSON.stringify(report());}
    return original(method,...args);
   };
  });
  assert.equal(await page.locator('[data-proxy="mmHealth"]').count(),1);
  await page.locator('[data-menu="mmCheckMenu"]').click();
  await page.locator('[data-proxy="mmHealth"]').click();
  await page.waitForSelector('.rename-dialog .mh-body');
  await page.waitForFunction(()=>document.querySelector('.mh-body').textContent.includes('12'));
  const body=await page.locator('.mh-body').innerText();
  assert(body.includes('缺封面 3'),body);assert(body.includes('孤儿附属 2'),body);assert(body.includes('失效索引 4'),body);ok('体检面板显示各类计数');
  assert(await page.locator('.mh-body').innerText().then(t=>t.includes('ghost.civitai.info')));ok('列出具体文件路径');
  const clean=page.locator('[data-mh=clean]');assert.equal(await clean.isVisible(),true);
  await clean.click();await page.waitForFunction(()=>document.querySelector('.mh-body').textContent.includes('失效索引 0'));
  assert.deepEqual(await page.evaluate(()=>window.__healthCalls),[true,false]);ok('清理失效索引后重新体检');
  assert((await page.locator('#toast').innerText()).includes('已清理 4'));ok('清理结果有回执');
  const box=await page.locator('.rename-dialog').boundingBox();
  assert(box.x>=0&&box.y>=0&&box.x+box.width<=1600&&box.y+box.height<=1000,JSON.stringify(box));ok('面板不越界');
  assert.equal(errors.length,0,JSON.stringify(errors));ok('没有前端异常');
  await page.locator('[data-mh=close]').click();await page.waitForFunction(()=>!document.querySelector('.mh-body'));assert.equal(await page.locator('.mh-body').count(),0);
  console.log('PASS '+passed+' library health checks');
 }finally{await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1;server.close();});
