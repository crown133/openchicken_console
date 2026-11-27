// UI-only fixtures: no microphone, model API, deployment or robot connection.
const {chromium}=require('/home/cyz/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
(async()=>{
 const browser=process.env.CDP_URL?await chromium.connectOverCDP(process.env.CDP_URL):await chromium.launch({headless:true,executablePath:'/usr/bin/google-chrome',args:['--no-sandbox']});
 const context=await browser.newContext({viewport:{width:1180,height:850}}),errors=[];
 try{
  for(const language of ['en','cn']){
   const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));
   await page.route('http://127.0.0.1:19293/**',route=>{
    const name=path.basename(new URL(route.request().url()).pathname);
    if(['voice.js','i18n.js','mouth-control.js','mouth-pwm.js','style.css'].includes(name))return route.fulfill({contentType:name.endsWith('.css')?'text/css':'text/javascript',body:fs.readFileSync(path.join(__dirname,'../web/src',name),'utf8')});
    return route.fulfill({contentType:'text/html',body:'<!doctype html><html><head><link rel="stylesheet" href="/style.css"></head><body style="padding:24px"><section id="voice" class="panel voice-panel"></section><section id="mouth"></section><section id="pwm"></section></body></html>'});
   });
   await page.goto(`http://127.0.0.1:19293/${language}/`);
   await page.evaluate(async()=>{
    const {VoicePanel}=await import('/voice.js');const {localize}=await import('/i18n.js?v=20261127-i18n');window.localize=localize;
    window.calls=[];window.voice={state:'idle',voices:['Cherry','Serena'],voice:'Cherry',robots:['fixture'],missing:[],model:'Qwen Omni',robot_id:'fixture',transcript:[],agent:{controlled:true,control:false}};
    window.ui=new VoicePanel(document.querySelector('#voice'),{context:()=>({id:'fixture',voice}),request:async(type,payload)=>calls.push({type,payload}),toast:text=>{window.notice=text}});ui.render();
   });
   const en=language==='en',label=selector=>page.locator(selector).textContent();
   assert.equal(await label('[data-voice-start]'),en?'Start conversation':'开始对话');
   for(const [state,expected] of [['idle','Not started'],['connecting','Connecting'],['listening','Listening'],['speaking','Speaking'],['paused','Paused'],['error','Error']]){
    await page.evaluate(state=>{voice.state=state;ui.render()},state);
    if(en){assert.equal(await label('[data-voice-badge]'),expected);assert.doesNotMatch(await label('#voice'),/[\u3400-\u9fff]/)}
   }
   await page.evaluate(()=>{voice.state='paused';ui.render()});
   assert.equal(await label('[data-voice-pause]'),en?'Resume':'继续');
   await page.click('[data-voice-pause]');assert.deepEqual(await page.evaluate(()=>calls.pop()),{type:'voice_pause',payload:{paused:false}});
   await page.evaluate(()=>{voice.state='idle';ui.render()});
   await page.locator('[data-voice-half]').check();await page.locator('[data-voice-speech]').check();await page.selectOption('[data-voice-voice]','Serena');await page.click('[data-voice-start]');
   assert.deepEqual(await page.evaluate(()=>calls.pop()),{type:'voice_start',payload:{half_duplex:true,speech:true,voice:'Serena'}});
   for(const patch of [{missing:['api_key','workspace_id']},{missing:[],robots:[]},{robots:['fixture'],error:'语音对话尚未连接'},{error:'',state:'listening',half_duplex:true},{half_duplex:false,gate:{level:-20,echo:-30,threshold:-25}},{agent:{controlled:true,active:true,last:'点头 3 次'}},{agent:{controlled:true,error:'人工操作接管'}},{agent:{controlled:false}},{agent:{controlled:true,control:true}},{agent:{controlled:true,last:'向 forward 走 2.0 秒'}}]){
    await page.evaluate(patch=>{Object.assign(voice,patch);ui.render()},patch);
    if(en)assert.doesNotMatch(await label('#voice'),/[\u3400-\u9fff]/);
   }
   await page.evaluate(()=>{
    voice.transcript=[{role:'you',time:1,text:'机器人 <img src=x onerror=alert(1)>'},{role:'robot',time:2,text:'你好，机器人'},{role:'tool',time:3,text:'已开始：点头 3 次，约 1.8 秒'},{role:'error',time:4,text:'语音对话尚未连接'}];voice.partial={you:'开始录制'};ui.render();localize(document.querySelector('#voice'));
   });
   assert.equal(await label('.voice-line.you:not(.partial) span'),'机器人 <img src=x onerror=alert(1)>');assert.equal(await page.locator('.voice-log img').count(),0);
   assert.equal(await label('.voice-line.robot span'),'你好，机器人');assert.equal(await label('.voice-line.partial span'),'开始录制');
   if(en){assert.doesNotMatch(await label('.voice-line.tool'),/[\u3400-\u9fff]/);assert.doesNotMatch(await label('.voice-line.error'),/[\u3400-\u9fff]/)}
   const attrs=await page.evaluate(()=>{
    const input=document.createElement('input');input.placeholder='开始录制';input.title='暂停曲线';input.setAttribute('aria-label','控制来源');localize(input);
    const raw=document.createElement('div');raw.innerHTML='<span translate="no" title="机器人">开始录制</span><span>开始录制</span>';localize(raw);
    return {placeholder:input.placeholder,title:input.title,label:input.getAttribute('aria-label'),raw:raw.firstChild.textContent,rawTitle:raw.firstChild.title,translated:raw.lastChild.textContent};
   });
   assert.deepEqual(attrs,{placeholder:en?'Record':'开始录制',title:en?'Pause chart':'暂停曲线',label:en?'Control source':'控制来源',raw:'开始录制',rawTitle:'机器人',translated:en?'Record':'开始录制'});
   await page.evaluate(async()=>{
    const {MouthControl}=await import('/mouth-control.js');const {MouthPwm}=await import('/mouth-pwm.js');const context=()=>({id:'fixture',online:false,allowed:false});const send=()=>{throw Error('Unexpected robot command')};
    window.mouth=new MouthControl(document.querySelector('#mouth'),{context,send});window.pwm=new MouthPwm(document.querySelector('#pwm'),{context,send});mouth.render();pwm.render();pwm.message('范围已保存到本机浏览器');
   });
   if(en){assert.doesNotMatch(await label('#mouth'),/[\u3400-\u9fff]/);assert.doesNotMatch(await label('#pwm'),/[\u3400-\u9fff]/)}
   if(process.env.SCREENSHOT_DIR)await page.locator('#voice').screenshot({path:path.join(process.env.SCREENSHOT_DIR,`voice-${language}.png`)});
   await page.setViewportSize({width:390,height:900});
   assert.ok(await page.locator('#voice').evaluate(el=>el.scrollWidth<=el.clientWidth),'Voice panel must fit a narrow screen');
   if(process.env.SCREENSHOT_DIR)await page.locator('#voice').screenshot({path:path.join(process.env.SCREENSHOT_DIR,`voice-${language}-mobile.png`)});
   await page.close();
  }
  assert.deepEqual(errors,[]);console.log('PASS: English/Chinese dynamic voice states, command payloads, errors, transcript preservation, attribute localization, mouth panels and narrow layout');
 }finally{await context.close();await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1});
