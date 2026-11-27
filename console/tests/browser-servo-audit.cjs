const {chromium}=require('/home/cyz/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true,args:['--no-sandbox','--disable-webgl']});
 const page=await browser.newPage({viewport:{width:1500,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.stack));
 const base=process.env.CONSOLE_URL||'http://127.0.0.1:18108';
 try{
 await page.goto(base+'/en/?mode=commissioning');
 const row=await page.evaluate(async()=>{const data=await(await fetch('/api/robots')).json();const saved=await(await fetch('/api/robots',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'save',revision:data.revision,robot:{robot_id:'servo-fixture',name:'Servo fixture',hostname:'fixture',address:'192.0.2.77',ssh_user:'robot',ssh_port:22,state_port:5557,control_port:5558,robot_public_key:'',notes:''}})})).json();return saved.robots.find(r=>r.robot_id==='servo-fixture');});
 await page.goto(base+'/en/?mode=commissioning&robot=servo-fixture');await page.click('[data-stage="2"]');await page.waitForSelector('.servo-audit [data-joint]');
 assert.equal(await page.locator('.servo-audit [data-joint]').count(),14);assert.ok(await page.locator('[data-read]').isEnabled(),'Read available before saving');
 const data=await page.evaluate(async id=>(await(await fetch(`/api/robots/${id}/management/joints`)).json()),row.id);assert.equal(data.revision,0);
 let finishApply=false,applied=0,ran=0,polls=0,job,latest=null;const operations=new Map();
 await page.route(`**/api/robots/${row.id}/management/preview`,async route=>{const operation=route.request().postDataJSON().operation;const response=operation==='joint_apply'?null:await route.fetch();const value=response?await response.json():{token:'apply-fixture',context:{settings:{admin_user:'root'}},operation};operations.set(value.token,operation);await route.fulfill({json:value});});
 await page.route(`**/api/robots/${row.id}/management/joints`,async route=>{const response=await route.fetch();const current=await response.json();if(!response.ok()){await route.fulfill({status:response.status(),json:current});return;}current.latest=latest;current.job=job;current.busy=['queued','running'].includes(job?.status);await route.fulfill({json:current});});
 await page.route(`**/api/robots/${row.id}/management/run`,async route=>{
  if(operations.get(route.request().postDataJSON().token)==='runtime_prepare'){await route.fulfill({json:{id:'runtime-job',profile_id:row.id,operation:'runtime_prepare',status:'completed',result:{state:'not_running',services:{}}}});return;}
  if(operations.get(route.request().postDataJSON().token)==='joint_apply'){
   applied++;latest={...latest,revision:1,rows:latest.rows.map((r,i)=>i===1?{...r,fields:{...r.fields,baud_register:4}}:i? r:{...r,fields:{...r.fields,pwm_slope:200,homing_offset:25},status:'match'}),result:{writes:[{id:10,field:'pwm_slope',before:255,expected:200,actual:200,status:'success'}]}};
   latest.job_id='apply-job';
   job={id:'apply-job',profile_id:row.id,operation:'joint_apply',status:'queued',result:latest,log:[]};
   await route.fulfill({json:job});return;
  }
  ran++;assert.equal(route.request().postDataJSON().password,'fixture-admin');
  if(ran===1)latest={job_id:'servo-job',captured_at:'fixture time',target:{address:row.address,port:22,user:'robot'},revision:0,rows:data.expected.map((j,i)=>({name:j.name,actual:{id:j.id,direction:0,homing_offset:j.homing_offset},fields:{...j,id_register:j.id,drive_mode:0,pwm_slope:255,return_delay:0,shutdown:52,hardware_error:i===0?4:0,torque:0,position_p_gain:200,position_i_gain:0,position_d_gain:0,pwm_limit:885,bus_watchdog:0},status:i===0?'unsafe':'match',differences:[]}))};
  job={id:'servo-job',profile_id:row.id,operation:'joint_readback',status:ran===1?'queued':'failed',error:ran===1?null:'robotd is active; refusing shared bus access',log:['Read-only fixture audit'],result:ran===1?latest:null};
  await route.fulfill({json:job});
 });
 await page.route('**/api/management/jobs/apply-job',route=>{job.status=finishApply?'completed':'running';return route.fulfill({json:job});});
 await page.route('**/api/management/jobs/servo-job',route=>{if(ran===1)job.status=++polls===1?'running':'completed';return route.fulfill({json:job});});
 // Periodic management refresh must not replace a focused select or close details.
 await page.locator('.servo-audit details > summary').nth(1).click();
 await page.locator('.servo-audit details > summary').nth(2).click();
 const select=await page.locator('[name=direction-0]').elementHandle();
 await select.focus();
 await page.waitForTimeout(6200);
 assert.ok(await select.evaluate(e=>e.isConnected&&document.activeElement===e),'Focused dropdown survives polling');
 assert.ok(await page.locator('.servo-audit details').nth(1).evaluate(e=>e.open));
 assert.ok(await page.locator('.servo-audit details').nth(2).evaluate(e=>e.open));
 await page.selectOption('[name=direction-0]','0');
 assert.equal(await page.locator('[name=direction-0]').inputValue(),'0');
 // A draft must not block reads or be overwritten by completed readback.
 await page.fill('[name=offset-0]','25');await page.fill('[name=pwm_slope-0]','200');assert.ok(await page.locator('[data-read]').isEnabled());
 await page.click('[data-action=joint]');await page.waitForSelector('.management-preview[open]');await page.fill('.management-preview [name=password]','fixture-admin');await page.click('.management-preview [type=submit]');
 await page.waitForFunction(()=>document.querySelector('[data-servo-progress]').textContent.includes('completed'));
 assert.equal(ran,1);assert.equal(await page.locator('[name=offset-0]').inputValue(),'25');assert.equal(await page.locator('[name=pwm_slope-0]').inputValue(),'200');
 assert.equal(await page.locator('[data-joint=right_hip_yaw] [data-register=pwm_slope] [data-measured]').innerText(),'255');
 assert.match(await page.locator('[data-joint=right_hip_yaw] [data-error-bits]').innerText(),/0x04.*Overheating/);
 assert.match(await page.locator('[data-servo-message]').innerText(),/not live/);
 await page.click('.servo-registers > summary');assert.equal(await page.locator('.servo-registers [data-register=position_p_gain]').first().innerText(),'200');
 await page.fill('[name=id-0]','11');await page.click('.servo-audit [type=submit]');await page.waitForFunction(()=>document.querySelector('[data-servo-message]').textContent.includes('unique'));
 await page.fill('[name=id-0]','10');await page.click('.servo-audit [type=submit]');await page.waitForFunction(()=>!document.querySelector('[data-servo-message]').textContent.includes('unique'));
 const saved=await page.evaluate(async id=>(await(await fetch(`/api/robots/${id}/management/joints`)).json()),row.id);
 assert.equal(saved.revision,1);assert.equal(saved.expected[0].pwm_slope,200);assert.equal(saved.expected[0].homing_offset,25);
 assert.equal(await page.locator('[name^=mechanical-],[name^=joint-note-]').count(),0);
 const pwmCell=page.locator('[data-joint=right_hip_yaw] [data-register=pwm_slope]');
 assert.ok(await pwmCell.evaluate(e=>e.classList.contains('servo-different')),'Saving references retains red difference');
 const red=await pwmCell.locator('[data-measured]').evaluate(e=>getComputedStyle(e).color);
 await page.click('[data-apply]');
 await page.waitForFunction(()=>document.querySelector('[data-servo-progress]').textContent.includes('running'));
 assert.equal(await pwmCell.locator('[data-measured]').innerText(),'255','Old measurement retained during write');
 assert.ok(await pwmCell.evaluate(e=>e.classList.contains('servo-different')));
 assert.equal(await pwmCell.locator('[data-measured]').evaluate(e=>getComputedStyle(e).color),red);
 assert.equal(await page.locator('[data-write-results]').count(),0,'Early backend readback is not shown before completion');
 finishApply=true;
 await page.waitForFunction(()=>document.querySelector('[data-servo-progress]').textContent.includes('completed'));
 await page.waitForSelector('[data-write-results]');assert.equal(applied,1);
 assert.ok(await pwmCell.evaluate(e=>!e.classList.contains('servo-different')));
 assert.notEqual(await pwmCell.locator('[data-measured]').evaluate(e=>getComputedStyle(e).color),red);
 assert.ok(await page.locator('[data-joint=right_hip_roll] [data-register=baud_register]').evaluate(e=>e.classList.contains('servo-different')),'Unwritten differences remain red after completion');
 assert.ok(await pwmCell.locator('[data-measured]').evaluate(e=>getComputedStyle(e).color===getComputedStyle(e.closest('table')).color),'Verified measurement uses normal text color');
 assert.match(await page.locator('[data-write-results]').innerText(),/PWM slope.*255.*200.*Success/s);
 assert.equal(await page.locator('[data-joint=right_hip_yaw] [data-register=pwm_slope] [data-measured]').innerText(),'200');
 // Busy bus errors appear in the N03 table, not just a hidden operation panel.
 await page.click('[data-read]');
 await page.waitForFunction(()=>document.querySelector('[data-servo-progress]').textContent.includes('refusing shared bus access'));assert.equal(ran,2);
 // Preview errors are retained too; no SSH call is made.
 await page.route(`**/api/robots/${row.id}/management/preview`,route=>route.fulfill({status:400,json:{error:'Set administrator SSH user to root'}}));
 await page.click('[data-read]');await page.waitForFunction(()=>document.querySelector('[data-servo-progress]').textContent.includes('administrator SSH'));
 assert.equal(ran,2);
 await page.locator('.servo-audit').screenshot({path:'/tmp/openchicken-n03-parameters.png'});
 for(const width of [1500,780,390]){await page.setViewportSize({width,height:1100});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`No page overflow ${width}`);}
 await page.goto(base+'/cn/?mode=commissioning&robot=servo-fixture');await page.click('[data-stage="2"]');await page.waitForSelector('.servo-audit [data-joint]');assert.match(await page.locator('.servo-audit table:has([data-joint]) thead').innerText(),/方向.*错误位/s);
 assert.deepEqual(errors,[]);console.log('PASS N03: read before save, draft preservation, registers and errors, save/validate, read/preview failures visible, bilingual/responsive. SSH mocked.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
