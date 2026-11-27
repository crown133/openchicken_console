import { errorSummary } from './error-summary.js';
import { english } from './i18n.js?v=20261127-i18n';
const t=(zh,en)=>english?en:zh;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const status={match:t('一致','Match'),different:t('有差异','Different'),missing:t('未读到','Missing'),incomplete:t('读数不完整','Incomplete read'),unsafe:t('力矩/报警待处理','Torque / fault')};
const direction=v=>v===0?t('正向','Normal'):v===1?t('反向','Reversed'):'—';
const hex=v=>Number.isInteger(v)?'0x'+v.toString(16).padStart(2,'0').toUpperCase():'—';
const parameters=[
 ['id','id_register','ID',0,252],['direction','direction',t('方向','Direction'),0,1],
 ['homing_offset','homing_offset','Homing Offset (count)',-2147483648,2147483647],
 ['pwm_slope','pwm_slope','PWM slope',0,255],['return_delay','return_delay','Return Delay (×2 µs)',0,254],
 ['shutdown','shutdown','Shutdown',0,255],['baud_register','baud_register',t('波特率代码','Baud code'),0,7],
 ['operating_mode','operating_mode',t('运行模式','Operating mode'),0,255],['protocol','protocol','Protocol',0,2],
];
const moreRegisters=[
 ['model_number',t('型号','Model')],['firmware',t('固件','Firmware')],['drive_mode','Drive Mode'],['secondary_id','Secondary ID'],
 ['position_p_gain','Position P'],['position_i_gain','Position I'],['position_d_gain','Position D'],
 ['pwm_limit','PWM limit'],['current_limit','Current limit (raw)'],['velocity_limit','Velocity limit (raw)'],
 ['min_position','Min position (count)'],['max_position','Max position (count)'],['temperature_limit','Temperature limit (°C)'],
 ['min_voltage_limit_raw','Min voltage (×0.1 V)'],['max_voltage_limit_raw','Max voltage (×0.1 V)'],
 ['startup_configuration','Startup configuration'],['profile_acceleration','Profile acceleration'],['profile_velocity','Profile velocity'],
 ['status_return_level','Status Return Level'],['bus_watchdog','Bus Watchdog (×20 ms)'],
 ['velocity_p_gain','Velocity P'],['velocity_i_gain','Velocity I'],['feedforward_1st','Feedforward 1'],['feedforward_2nd','Feedforward 2'],
 ['moving_threshold','Moving threshold'],['registered_instruction','Registered instruction'],['backup_ready','Backup ready'],['led','LED'],
 ['goal_position','Goal position (count)'],['goal_velocity','Goal velocity (raw)'],['goal_current','Goal current (raw)'],['goal_pwm','Goal PWM (raw)'],
 ['present_position','Position (count)'],['present_velocity','Velocity (raw)'],['present_current','Current (raw)'],['input_voltage_raw','Voltage (×0.1 V)'],['temperature','Temperature (°C)'],
];
const inputName=(key,i)=>`${key==='homing_offset'?'offset':key}-${i}`;
function fault(value){
 if(!Number.isInteger(value))return '—';
 const bits=[[1,t('电压','Voltage')],[4,t('过温','Overheating')],[8,t('编码器','Encoder')],[16,t('电击','Electrical shock')],[32,t('过载','Overload')]];
 const labels=bits.filter(([bit])=>value&bit).map(([,label])=>label);
 if(value&~61)labels.push(t('其它位','Other bits'));
 return `${hex(value)}${labels.length?' · '+labels.join(' / '):''}`;
}
export class ServoAudit {
 constructor(anchor,preview){
  this.root=document.createElement('section');this.root.className='servo-audit';this.root.hidden=true;
  anchor.querySelector('.commissioning-grid').before(this.root);this.preview=preview;this.generation=0;
 }
 setProfile(row,visible=this.visible){
  const entering=visible&&!this.visible;
  this.visible=visible;this.root.hidden=!visible;
  const key=JSON.stringify([row?.id,row?.address,row?.ssh_port,row?.ssh_user]);
  if(key!==this.key){this.key=key;this.row=row;this.data=null;this.dirty=false;this.readError='';this.generation++;this.root.textContent='';}
  if(visible&&!this.dirty&&(entering||!this.data))void this.refresh();
 }
 async api(body){
  const response=await fetch(`/api/robots/${this.row.id}/management/joints`,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'});
  const data=await response.json();if(!response.ok)throw Error(data.error);return data;
 }
 async refresh(){
  if(!this.row){this.root.textContent=t('先选择机器人档案','Select a robot dossier first');return;}
  const generation=this.generation;
  try{
   const data=await this.api();if(generation!==this.generation||this.data&&data.revision<this.data.revision)return;
   // The backend can store readback just before it marks the write job completed.
   // Keep the previous measurements visible until the job reaches a terminal state.
   if(data.job?.operation==='joint_apply'&&['queued','running'].includes(data.job.status)&&data.latest?.job_id===data.job.id){
    const previous=this.data?.latest;
    data.latest=(previous&&previous.job_id!==data.job.id?previous:data.job.before)||null;
   }
   const draft=this.dirty?Array.from(this.root.querySelector('form').elements).filter(e=>e.name).map(e=>[e.name,e.value]):null;
   this.data=data;this.render();
   if(draft){const form=this.root.querySelector('form');for(const [key,value] of draft){if(form.elements.namedItem(key))form.elements.namedItem(key).value=value;}this.markDraft();}
  }catch(e){if(generation===this.generation){const note=this.root.querySelector('[data-servo-progress]');if(note)note.textContent=e.message;else this.root.textContent=e.message;}}
 }
 markDraft(){
  this.dirty=true;
  this.root.querySelectorAll('[data-diff]').forEach(cell=>cell.textContent=t('待保存后比较','Save to compare'));
 }
 async read(operation='joint_readback'){
  if(this.reading||this.data?.busy)return;
  if(!this.data)await this.refresh();if(!this.data)return;
  if(operation==='joint_apply'&&(this.dirty||!this.data.confirmed)){if(!await this.save())return;}
  const note=this.root.querySelector('[data-servo-progress]');
  if(this.root.querySelector('[name=script]').value!==this.data.script){note.textContent=t('审计脚本路径已修改，请先保存路径。','Audit path changed; save the path first.');return;}
  this.readError='';this.reading=true;this.root.querySelector('[data-read]').disabled=true;
  note.textContent=t('准备读取…','Preparing read…');
  let error='';
  try{error=await this.preview(operation);}catch(e){error=e.message;}
  finally{this.reading=false;this.readError=error||'';await this.refresh();}
 }
 async save(){
  const form=this.root.querySelector('form');if(!form.reportValidity())return false;
  const generation=this.generation,data=this.data,values=new FormData(form);
  const body={revision:data.revision,script:values.get('script'),notes:data.notes||'',expected:data.expected.map((j,i)=>({name:j.name,...Object.fromEntries(parameters.map(([key])=>[key,Number(values.get(inputName(key,i)))]))}))};
  try{const result=await this.api(body);if(generation!==this.generation)return false;this.dirty=false;this.data=result;this.render();return true;}
  catch(e){if(generation===this.generation)this.root.querySelector('[data-servo-message]').textContent=e.message;return false;}
 }
 render(){
  const expanded=Array.from(this.root.querySelectorAll('details'),e=>e.open);
  const tableScroll=Array.from(this.root.querySelectorAll('.servo-table-scroll'),e=>e.scrollLeft);
  const data=this.data,last=data.latest;
  const sameTarget=last?.target?.address===this.row.address&&last?.target?.port===this.row.ssh_port&&last?.target?.user===this.row.ssh_user;
  const current=sameTarget&&last.revision===data.revision;
  const actualFor=j=>sameTarget?last.rows.find(r=>r.name===j.name):null;
  const fieldValue=(actual,key)=>key==='direction'?actual?.actual?.direction:actual?.fields?.[key]??(key==='id_register'?actual?.actual?.id:key==='homing_offset'?actual?.actual?.homing_offset:null);
  const format=(key,value)=>key==='direction'?direction(value):key==='shutdown'?hex(value):value??'—';
  this.root.innerHTML=`<h3>N03 · ${t('14 关节参数差异与回读','14-joint parameter diff & readback')}</h3>
   <p class="servo-instructions">${t('先读取。每格上方为实测，下方为可编辑参考值；保存只更新档案，不写舵机。波特率代码 3 = 1 Mbps，运行模式 3 = 位置控制。','Read first. Each cell shows the measured value above an editable reference; saving updates the dossier only. Baud code 3 = 1 Mbps; operating mode 3 = position control.')}</p>
   <form><div class="management-actions"><button class="primary" type="button" data-read>${t('读取参数并比较','Read & compare parameters')}</button><button type="button" data-apply ${!sameTarget?'disabled':''}>${t('一键配置差异','Apply differences')}</button><button type="submit">${t('保存参考值','Save references')}</button><button type="button" data-reload>${t('重新加载','Reload')}</button><button type="button" data-export ${!last?'disabled':''}>${t('导出读数','Export readback')}</button></div>
   <p data-servo-progress role="status">${esc(this.readError?errorSummary(this.readError):(data.job?`${data.job.status}${data.job.error?' · '+errorSummary(data.job.error):''}`:''))}</p>
   <p data-servo-message role="status">${last?`${esc(last.captured_at)} · ${current?t('上次读取快照（非实时）','Last read snapshot (not live)'):t('旧记录，需重新读取','Older record; read again')}`:t('尚未读取；点击“读取参数并比较”。','Not read yet; select Read & compare parameters.')}${!data.confirmed?' · '+t('参考值尚未确认','References not confirmed'):''}</p>
   <p class="hint">${t('一键配置会保存当前参考值，仅写入方向、Homing Offset、PWM slope、Return Delay、Shutdown 与运行模式的差异，并回读。ID、波特率、协议和错误位不写入。','Apply differences saves current references, writes changed direction, Homing Offset, PWM slope, Return Delay, Shutdown and operating mode, then reads back. ID, baud, protocol and hardware error are not written.')}</p>
   ${last?.result?.writes?`<div data-write-results class="servo-table-scroll"><h4>${t('配置结果','Configuration results')}</h4>${last.result.writes.length?`<table><thead><tr><th>ID</th><th>${t('参数','Parameter')}</th><th>${t('写入前','Before')}</th><th>${t('期望','Expected')}</th><th>${t('回读','Readback')}</th><th>${t('结果','Result')}</th></tr></thead><tbody>${last.result.writes.map(w=>`<tr><td>${w.id}</td><td>${esc(parameters.find(([key])=>key===w.field)?.[2]||w.field)}</td><td>${esc(w.before)}</td><td>${esc(w.expected)}</td><td>${esc(w.actual??'—')}</td><td>${esc(w.status==='success'?t('成功','Success'):w.status==='failed'?t('回读不一致','Readback mismatch'):t('未确认','Unconfirmed'))}${w.error?' · '+esc(errorSummary(w.error)):''}</td></tr>`).join('')}</tbody></table>`:t('可配置参数均一致，无需写入。','Writable parameters already match; no writes needed.')}</div>`:''}
   <div class="servo-table-scroll"><table><thead><tr><th>${t('关节','Joint')}</th>${parameters.slice(0,6).map(([, ,label])=>`<th>${label}</th>`).join('')}<th>${t('错误位','Hardware error')}</th><th>${t('力矩','Torque')}</th><th>${t('比较','Comparison')}</th>${parameters.slice(6).map(([, ,label])=>`<th>${label}</th>`).join('')}</tr></thead><tbody>${data.expected.map((j,i)=>{
    const actual=actualFor(j);
    const cells=parameters.map(([key,field,label,min,max])=>{
     const value=fieldValue(actual,field),name=inputName(key,i),different=sameTarget&&value!=null&&value!==j[key];
     return `<td class="${different?'servo-different':''}" data-register="${key}"><strong data-measured>${esc(format(key,value))}</strong>${key==='direction'?`<select name="${name}" aria-label="${esc(j.name)} direction"><option value="0" ${j.direction===0?'selected':''}>${direction(0)}</option><option value="1" ${j.direction===1?'selected':''}>${direction(1)}</option></select>`:`<input name="${name}" aria-label="${esc(j.name+' '+label)}" type="number" min="${min}" max="${max}" required value="${j[key]}">`}</td>`;
    });
    return `<tr data-joint="${esc(j.name)}"><th>${esc(j.name)}</th>${cells.slice(0,6).join('')}<td data-error-bits>${esc(fault(actual?.fields?.hardware_error))}</td><td>${actual?.fields?.torque===0?t('关闭','Off'):actual?.fields?.torque===1?t('开启','On'):'—'}</td><td data-diff>${current?status[actual?.status]||'—':t('待检查','Not checked')}${current&&!data.confirmed?' · '+t('参考比较','Reference comparison'):''}</td>${cells.slice(6).join('')}</tr>`;
   }).join('')}</tbody></table></div>
   <details class="servo-registers"><summary>${t('更多寄存器 · PID、限值、启动与反馈','More registers · PID, limits, startup & feedback')}</summary><p>${t('以下均为实际读回值。PID 与 Profile 随运行阶段变化，不按固定值判失败。','Actual readback only. PID and Profile values depend on runtime phase and are not judged against fixed defaults.')}</p><div class="servo-table-scroll"><table><thead><tr><th>${t('关节','Joint')}</th>${moreRegisters.map(([,label])=>`<th>${label}</th>`).join('')}</tr></thead><tbody>${data.expected.map(j=>`<tr><th>${esc(j.name)}</th>${moreRegisters.map(([key])=>`<td data-register="${key}">${esc(actualFor(j)?.fields?.[key]??'—')}</td>`).join('')}</tr>`).join('')}</tbody></table></div></details>
   <details><summary>${t('脚本路径','Audit path')}</summary><label>${t('机器人端审计脚本','Robot audit script')}<input name="script" required value="${esc(data.script)}"></label></details></form>
   <details><summary>${t('诊断记录','Diagnostics')}</summary><pre data-servo-log>${esc([this.readError||data.job?.error,...(data.job?.log||[])].filter(Boolean).join('\n'))}</pre><pre>${esc(last?JSON.stringify(last,null,2):'')}</pre></details>`;
  this.root.querySelectorAll('details').forEach((e,i)=>e.open=expanded[i]||false);
  this.root.querySelectorAll('.servo-table-scroll').forEach((e,i)=>e.scrollLeft=tableScroll[i]||0);
  const form=this.root.querySelector('form'),message=this.root.querySelector('[data-servo-message]');
  if(data.busy)form.querySelectorAll('input,select,button').forEach(e=>e.disabled=true);
  form.oninput=()=>this.markDraft();
  form.onsubmit=event=>{event.preventDefault();void this.save();};
  this.root.querySelector('[data-apply]').onclick=()=>void this.read('joint_apply');
  this.root.querySelector('[data-read]').onclick=()=>void this.read();
  this.root.querySelector('[data-reload]').onclick=()=>{if(this.dirty&&!confirm(t('放弃未保存的修改？','Discard unsaved references?')))return;this.dirty=false;void this.refresh();};
  this.root.querySelector('[data-export]').onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(last,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download=`${this.row.robot_id}-N03-${last.job_id}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
 }
 async showJob(job){
  const generation=this.generation;
  if(job.profile_id!==this.row?.id||!this.root.querySelector('[data-servo-progress]'))return;
  this.readError=job.error||'';
  if(!['queued','running'].includes(job.status))await this.refresh();
  if(generation!==this.generation||!this.root.querySelector('[data-servo-progress]'))return;
  this.root.querySelector('[data-servo-progress]').textContent=`${job.status}${job.error?' · '+errorSummary(job.error):''}`;
  this.root.querySelector('[data-servo-log]').textContent=[job.error,...(job.log||[])].filter(Boolean).join('\n');
 }
}
