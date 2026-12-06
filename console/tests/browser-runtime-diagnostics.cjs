const {chromium}=require('/home/cyz/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const qa=path.resolve(__dirname,'../../qa');
(async()=>{
 fs.mkdirSync(qa,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
   window.scenario='missing';window.sent=[];
   const Native=WebSocket;
   window.WebSocket=class extends Native{
    set onmessage(fn){super.onmessage=e=>{
     const d=JSON.parse(e.data);
     if(d.type==='state')for(const r of d.robots||[]){
      Object.assign(r,{source:'robot',protocol:'openchicken-runtime-v1',online:true,
       runtime_status:scenario==='normal'?'connected':'disconnected',
       runtime_health:scenario==='normal'?{healthy:true}:{healthy:false,degraded:true,
        bus:{missing:r.joints.map(j=>j.id)},control_loop:{ticks:0}},
       enabled:scenario==='normal'?false:null,bringup:scenario==='normal'?'Limp':null,
       controlled:false,control_channel:'connected',control_source:{mode:'console',available:true},imu:null,
       head_imu:{valid:true,frame:'head_to_world',quat_order:'wxyz',quat:[1,0,0,0],
        sample_time:r.sample_time,gyro_rad_s:[.1,.2,.3],accel_m_s2:[0,0,9.8],temperature_c:28}});
      r.system.cpu_temp=42;r.system.voltage=null;r.torqued=null;
      for(const [i,j] of r.joints.entries())Object.assign(j,{valid:scenario==='normal'&&i===0,
       position:scenario==='normal'&&i===0?.125:null,current_ma:null,temperature:null,
       voltage:null,requested:null,submitted:null,velocity:null,error:null,torque:null,
       p:null,i:null,d:null,pwm_slope:null,pwm_limit:null,homing_offset:null,drive_mode:null});
      if(scenario==='offline')r.online=false;
      if(scenario==='unavailable')r.runtime_health=null;
      if(scenario==='no-head')r.head_imu=null;
     }
     fn({data:JSON.stringify(d)});
    };}
    send(raw){const m=JSON.parse(raw);sent.push(m);super.send(raw);}
   };
  });
  const base=process.env.CONSOLE_TEST_URL||'http://127.0.0.1:18166';
  for(const lang of ['cn','en']){
   await page.goto(`${base}/${lang}/?mode=monitor`);
   await page.waitForFunction(text=>document.querySelector('#machine-state').textContent===text,lang==='cn'?'等待硬件':'Waiting for hardware');
   await page.waitForFunction(text=>document.querySelector('#mode-banner').textContent.includes(text),lang==='cn'?'舵机未响应':'Servos not responding');
   assert.match(await page.locator('#mode-banner').textContent(),/10, 11/);
   assert.match(await page.locator('.robot-card').textContent(),lang==='cn'?/在线/:/Online/);
   assert.match(await page.locator('#metrics').textContent(),/42.0/);
   assert.notEqual(await page.locator('#head-imu-roll').textContent(),'—');
   assert.equal(await page.locator('#imu-roll').textContent(),'—');
   assert.equal(await page.locator('[data-joint="10"] .node-value').textContent(),'—');
   for(const id of ['start','claim','enable'])assert.equal(await page.locator('#'+id).isDisabled(),true);
   await page.screenshot({path:path.join(qa,`missing-servos-${lang}.png`),fullPage:true});
   await page.evaluate(()=>scenario='no-head');
   await page.waitForFunction(()=>document.querySelector('#head-imu-roll').textContent==='—');
   await page.evaluate(()=>scenario='unavailable');
   await page.waitForFunction(text=>document.querySelector('#machine-state').textContent===text,lang==='cn'?'运控服务未连接':'Runtime service unavailable');
   assert.match(await page.locator('#metrics').textContent(),/42.0/);
   await page.evaluate(()=>scenario='offline');
   await page.waitForFunction(text=>document.querySelector('#machine-state').textContent===text,lang==='cn'?'离线':'Offline');
   assert.doesNotMatch(await page.locator('#metrics').textContent(),/42.0/);
   assert.equal(await page.locator('#head-imu-roll').textContent(),'—');
   await page.evaluate(()=>scenario='normal');
   await page.waitForFunction(()=>document.querySelector('#machine-state').textContent==='Limp'&&!document.querySelector('#claim').disabled);
   assert.notEqual(await page.locator('[data-joint="10"] .node-value').textContent(),'—');
   assert.equal(await page.locator('[data-joint="11"] .node-value').textContent(),'—');
   assert.equal(await page.locator('#enable').isDisabled(),true,'No automatic claim or enable on recovery');
   assert.ok(await page.evaluate(()=>sent.every(m=>m.type==='set_mode')),'No motion commands while displaying or recovering');
   await page.locator('#claim').click();
   await page.waitForFunction(()=>sent.some(m=>m.type==='claim'));
   await page.evaluate(()=>scenario='missing');
   await page.waitForFunction(()=>sent.some(m=>m.type==='release'));
   await page.waitForFunction(()=>document.querySelector('#start').disabled);
   assert.ok(await page.evaluate(()=>sent.every(m=>['set_mode','claim','release'].includes(m.type))));
  }
  assert.deepEqual(errors,[]);
  console.log('PASS: CN/EN missing hardware, independent sensors, missing joints, service loss, network loss, recovery, original control limits, no automatic commands.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
