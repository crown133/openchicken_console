const {chromium}=require('/home/cyz/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/google-chrome',headless:true,args:['--no-sandbox']});
 const page=await browser.newPage(),base=process.env.CONSOLE_URL||'http://127.0.0.1:18108',errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 try{
 await page.route('**/en/runtime-fixture',r=>r.fulfill({contentType:'text/html',body:'<div id="mode-banner"></div>'}));await page.goto(base+'/en/runtime-fixture');
 const result=await page.evaluate(async()=>{
  const {RuntimeMaintenance}=await import('/src/runtime-maintenance.js');const {sshCredentials}=await import('/src/ssh-credentials.js');
  const row={id:'fixture',robot_id:'fixture',address:'192.0.2.2',ssh_user:'robot',ssh_port:22};sshCredentials.select(row);
  const calls=[];let failure=false;
  const management={working:false,operationError:'',async run(fn){this.working=true;this.operationError='';try{await fn();}catch(e){this.operationError=e.message;}finally{this.working=false;}},async perform(operation){calls.push(operation);if(failure)throw Error('SSH unavailable');return {result:{state:operation==='runtime_prepare'?'not_running':'restored',services:{}}};}};
  const ui=new RuntimeMaintenance(management);ui.sync(row,'commissioning');const withoutPassword=calls.length;
  sshCredentials.set(row,'root','fixture');await new Promise(r=>setTimeout(r,30));const first=[...calls];
  for(let i=0;i<10;i++)ui.sync(ui.row,'commissioning');await new Promise(r=>setTimeout(r,30));const repeated=[...calls];
  const text=ui.root.textContent;ui.sync(ui.row,'monitor');const beforeRestore=calls.length;ui.root.querySelector('button').click();await new Promise(r=>setTimeout(r,30));const afterRestore=[...calls];
  failure=true;ui.sync(ui.row,'commissioning');await new Promise(r=>setTimeout(r,30));const failed=calls.length;
  for(let i=0;i<10;i++)ui.sync(ui.row,'commissioning');await new Promise(r=>setTimeout(r,30));
  return {withoutPassword,first,repeated,text,beforeRestore,afterRestore,failed,afterFailure:calls.length,error:ui.root.textContent};
 });
 assert.equal(result.withoutPassword,0);assert.deepEqual(result.first,['runtime_prepare']);assert.deepEqual(result.repeated,result.first);
 assert.match(result.text,/Runtime not running/);assert.equal(result.beforeRestore,1);assert.deepEqual(result.afterRestore,['runtime_prepare','runtime_restore']);assert.equal(result.afterFailure,result.failed);assert.match(result.error,/SSH unavailable/);assert.deepEqual(errors,[]);
 console.log('PASS runtime UI: credentials prerequisite, one preparation per entry, no inactive retry loop, explicit restore, persistent failure. No robot connections.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
