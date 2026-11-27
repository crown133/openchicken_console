import { errorSummary } from './error-summary.js';
import { english } from './i18n.js?v=20261127-i18n';
import { sshCredentials } from './ssh-credentials.js';
const t=(zh,en)=>english?en:zh;
export class RuntimeMaintenance {
 constructor(management){
  this.management=management;this.root=document.createElement('div');this.root.className='runtime-maintenance notice';this.root.hidden=true;
  this.root.innerHTML='<span role="status"></span><button type="button"></button>';
  document.getElementById('mode-banner').after(this.root);
  this.root.querySelector('button').onclick=()=>void this.run(this.mode==='commissioning'?'runtime_prepare':'runtime_restore');
  sshCredentials.subscribe(()=>this.autoPrepare());
  management.onRuntimeResult=job=>{if(job.profile_id!==this.row?.id)return;this.attempted=true;this.error='';this.row={...this.row,runtime_maintenance:{...this.row.runtime_maintenance,...job.result,mode:job.operation==='runtime_prepare'?'commissioning':'monitor'}};this.render();};
 }
 sync(row,mode){
  const key=JSON.stringify([row?.id,row?.address,row?.ssh_user,row?.ssh_port,mode]);
  if(key!==this.key){this.key=key;this.attempted=false;this.error='';}
  this.row=row;this.mode=mode;this.render();this.autoPrepare();
 }
 autoPrepare(){
  const user=this.row?.management_settings?.admin_user||'root';
  if(this.mode==='commissioning'&&this.row&&!this.attempted&&!this.busy&&sshCredentials.get(this.row,user))void this.run('runtime_prepare');
 }
 async run(operation){
  if(this.busy||!this.row)return;
  if(this.management.working){this.error=t('等待当前操作完成后重试','Wait for the current operation, then retry');this.render();return;}
  this.attempted=true;this.busy=true;this.error='';const key=this.key;this.render();
  let result;
  try{
   await this.management.run(async()=>{result=await this.management.perform(operation,{wait:true});});
   if(key!==this.key)return;
   if(this.management.operationError)this.error=this.management.operationError;
   else if(result)this.row={...this.row,runtime_maintenance:{...this.row.runtime_maintenance,...result.result,mode:operation==='runtime_prepare'?'commissioning':'monitor'}};
   else this.error=t('未执行；连接 SSH 后重试','Not executed; connect SSH and retry');
  }finally{this.busy=false;this.render();}
 }
 render(){
  const stored=this.row?.runtime_maintenance,config=this.mode==='commissioning';
  this.root.hidden=!this.row||(!config&&stored?.mode!=='commissioning'&&!this.busy&&!this.error);
  let message=errorSummary(this.error||stored?.error);
  if(!message)message=this.busy?t('正在检查并切换运控服务…','Checking and switching runtime services…'):stored?.mode==='commissioning'&&['stopped','not_running'].includes(stored.state)?t('运控未运行 · N03 可读取参数；关节读数为快照','Runtime not running · N03 can read parameters; joint readback is a snapshot'):config?t('进入配置需检查运控状态；连接管理员 SSH 后自动准备','Commissioning requires a runtime check; connects automatically once administrator SSH credentials are available'):t('运控服务已停止，可按需恢复','Runtime services are stopped; restore when needed');
  this.root.querySelector('span').textContent=message;
  const button=this.root.querySelector('button');button.disabled=this.busy;
  button.textContent=config?t('检查并准备配置','Check & prepare commissioning'):t('恢复运控服务','Restore runtime services');
 }
}
