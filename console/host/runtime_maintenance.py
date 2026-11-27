"""SSH-only commissioning preparation. No installation, init or torque enable."""
from host.ssh_checks import stamp

SERVICES = ('padd', 'netpadd', 'robotd', 'openchicken-agent')
REMOTE = r'''
import json,os,socket,subprocess,time
SERVICES=('padd','netpadd','robotd','openchicken-agent')
def states():
 result={}
 for name in SERVICES:
  p=subprocess.run(['systemctl','show',name+'.service','--property=LoadState,ActiveState'],capture_output=True,text=True,timeout=5)
  state=dict(line.split('=',1) for line in p.stdout.splitlines() if '=' in line)
  if state.get('LoadState') not in ('loaded','not-found') or state.get('ActiveState') not in ('active','inactive','failed'):
   raise RuntimeError('Cannot determine stable service state: '+name)
  result[name]=state
 return result

def change(verb,name):
 p=subprocess.run(['systemctl',verb,name+'.service'],capture_output=True,text=True,timeout=25)
 if p.returncode:raise RuntimeError(name+': '+(p.stderr or p.stdout)[-1000:])

def limp(path,request_relax):
 with socket.socket(socket.AF_UNIX) as s:
  s.settimeout(3)
  ready_deadline=time.monotonic()+(0 if request_relax else 10)
  while True:
   try:s.connect(path);break
   except (FileNotFoundError,ConnectionRefusedError):
    if time.monotonic()>=ready_deadline:raise RuntimeError('robotd socket is not ready: '+path+'; check robotd service startup') from None
    time.sleep(0.1)
  f=s.makefile('rwb')
  def send(identity,method,params):
   f.write((json.dumps(dict(jsonrpc='2.0',id=identity,method=method,params=params))+'\n').encode());f.flush()
  if request_relax:send(1,'robot.relax',{})
  send(2,'robot.subscribe',{'hz':10})
  accepted=not request_relax;deadline=time.monotonic()+8
  while time.monotonic()<deadline:
   line=f.readline(1048576)
   if not line:raise RuntimeError('robotd state stream closed')
   reply=json.loads(line)
   if reply.get('error'):raise RuntimeError(str(reply['error']))
   if reply.get('id')==1:accepted=True
   state=reply.get('params',{})
   if accepted and reply.get('method')=='robot.state' and state.get('enabled') is False and state.get('bringup')=='Limp':return
  raise RuntimeError('robotd has not confirmed Limp / enabled=false; service shutdown cancelled')

def run(action,path,restore):
 if os.geteuid()!=0:raise RuntimeError('Administrator SSH is required to manage services')
 before=states();active=[name for name,s in before.items() if s['ActiveState']=='active']
 if action=='inspect':return dict(services=before,active=active)
 changed=[]
 if action=='prepare':
  if not active:return dict(services=before,changed=[],state='not_running')
  # Stop command producers before requesting relax; leave configd and tofd untouched.
  for name in ('padd','netpadd','openchicken-agent'):
   if name in active:change('stop',name);changed.append(name)
  if 'robotd' in active:
   limp(path,True);change('stop','robotd');changed.append('robotd')
  after=states()
  if any(s['ActiveState']=='active' for s in after.values()):raise RuntimeError('Runtime services are still active')
  return dict(services=after,changed=changed,state='stopped')
 if action!='restore' or any(name not in SERVICES for name in restore):raise RuntimeError('Invalid service operation')
 for name in ('robotd','openchicken-agent','padd','netpadd'):
  if name not in restore:continue
  if before[name]['LoadState']!='loaded':raise RuntimeError('Service is no longer installed: '+name)
  if name not in active:change('start',name);changed.append(name)
  if name=='robotd':limp(path,False)
 after=states()
 if any(after[name]['ActiveState']!='active' for name in restore):raise RuntimeError('Some services did not start')
 return dict(services=after,changed=changed,state='restored')
'''

class RuntimeMaintenance:
    def __init__(self,jobs,console):
        self.jobs,self.console=jobs,console
        for row in jobs.registry.public()['robots']:
            saved=row.get('runtime_maintenance',{})
            if saved.get('mode')=='commissioning' and saved.get('target')==jobs.checks.target(row):
                console.maintenance_robots.add(row['robot_id'])

    def preview(self,identity,operation):
        if operation not in ('runtime_prepare','runtime_restore'):raise ValueError('Unknown runtime operation')
        return self.jobs.preview(identity,operation,dict(services=list(SERVICES),scope='Inspect first. Stop only active services; restore only services stopped for commissioning. No init or enable.'))

    async def execute(self,job,session):
        config=job['settings'];identity=job['profile_id'];robot=job['robot_id']
        async def remote(action,restore=()):
            return await session.ssh(['python3','-c',REMOTE+'\nprint(json.dumps(run('+repr(action)+','+repr(config['robot_socket'])+','+repr(list(restore))+')))'],True,150)
        observed=await remote('inspect')
        saved=self.jobs.row(identity).get('runtime_maintenance',{})
        matching=saved.get('target')==job['target'] and saved.get('settings')==config
        restore=saved.get('restore_services',[]) if matching else []
        prepare=job['operation']=='runtime_prepare'
        if prepare:
            restore=sorted(set(restore)|set(observed['active'])) if saved.get('mode')=='commissioning' and matching else observed['active']
            self.console.maintenance_robots.add(robot)
            self.console.runtime_owners.pop(robot,None)
            self.jobs.registry.record_management(identity,'runtime_maintenance',dict(mode='commissioning',state='preparing',target=job['target'],settings=config,restore_services=restore))
        elif not matching or saved.get('mode')!='commissioning':
            raise ValueError('No matching commissioning service record to restore')
        job.update(mutation_started=bool(observed['active'] if prepare else restore),config_result='unknown');self.jobs.save(job)
        try:
            result=await remote('prepare' if prepare else 'restore',restore)
        except Exception as error:
            self.jobs.registry.record_management(identity,'runtime_maintenance',dict(state='failed',error=str(error),at=stamp()))
            raise
        if not prepare:self.console.maintenance_robots.discard(robot)
        job['result']=result;job['config_result']='confirmed';job['load_result']='not_applicable'
        self.jobs.registry.record_management(identity,'runtime_maintenance',dict(mode='commissioning' if prepare else 'monitor',state=result['state'],error='',at=stamp(),services=result['services'],restore_services=restore if prepare else []))
