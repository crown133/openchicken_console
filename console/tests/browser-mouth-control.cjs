const {chromium}=require('/home/cyz/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
 const b=(process.env.CDP_URL?await chromium.connectOverCDP(process.env.CDP_URL):await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']}));
 try{
  const p=await b.newPage();const errors=[];p.on('pageerror',e=>errors.push(e.message));
  await p.route('http://127.0.0.1:19292/**',r=>{const u=new URL(r.request().url());return r.fulfill(u.pathname==='/i18n.js'?{contentType:'text/javascript',body:fs.readFileSync(path.join(__dirname,'../web/src/i18n.js'),'utf8')}:u.pathname==='/mouth-control.js'?{contentType:'text/javascript',body:fs.readFileSync(path.join(__dirname,'../web/src/mouth-control.js'),'utf8')}:{contentType:'text/html',body:'<div id="mouth"></div>'});});
  await p.goto('http://127.0.0.1:19292/');await p.bringToFront();
  await p.evaluate(async()=>{
   const {MouthControl}=await import('/mouth-control.js');window.calls=[];window.ctx={id:'test',allowed:true,state:{backend:'pwm',available:true,enabled:false}};
   window.ui=new MouthControl(document.querySelector('#mouth'),{context:()=>ctx,send:(id,payload)=>{calls.push({id,...payload});return true;}});ui.render();
  });
  assert.equal(await p.evaluate(()=>calls.length),0);
  assert.equal(await p.locator('[data-mouth-slider]').isDisabled(),true);
  await p.locator('[data-mouth-start]').click();await p.waitForTimeout(100);
  assert.equal(await p.evaluate(()=>calls[0].open),0,'explicit start first sends neutral');
  await p.locator('[data-mouth-slider]').fill('75');await p.waitForTimeout(160);
  assert.equal(await p.evaluate(()=>calls.at(-1).open),.75);
  await p.evaluate(()=>window.dispatchEvent(new Event('blur')));await p.waitForTimeout(180);
  assert.equal(await p.evaluate(()=>calls.at(-1).open),0);assert.equal(await p.evaluate(()=>ui.active),false);
  const n=await p.evaluate(()=>calls.length);await p.waitForTimeout(200);assert.equal(await p.evaluate(()=>calls.length),n);
  await p.evaluate(()=>{ctx.allowed=false;ui.render();});assert.equal(await p.locator('[data-mouth-start]').isDisabled(),true);
  assert.deepEqual(errors,[]);console.log('PASS: startup idle, explicit neutral, normalized mouth target, focus-loss close, no renewal, source gate');
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
