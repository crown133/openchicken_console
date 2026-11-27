import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase,TestCase
from unittest.mock import AsyncMock,Mock,MagicMock,patch
from host.runtime_maintenance import REMOTE,RuntimeMaintenance,SERVICES
from host.management_jobs import ManagementJobs
from host.robot_registry import RobotRegistry
from host.ssh_checks import SshChecks

def states(active=(),missing=()):
 return {n:dict(LoadState='not-found' if n in missing else 'loaded',ActiveState='active' if n in active else 'inactive') for n in SERVICES}

class RemoteTests(TestCase):
 def setUp(self):
  self.ns={};exec(REMOTE,self.ns);self.ns['change']=Mock();self.ns['limp']=Mock()
  root=patch('os.geteuid',return_value=0);root.start();self.addCleanup(root.stop)
 def run_remote(self,action,restore=()):return self.ns['run'](action,'/run/robotd/robotd.sock',restore)
 def test_first_boot_does_not_stop_or_relax(self):
  for missing in [SERVICES,()]:
   self.ns['states']=Mock(return_value=states(missing=missing))
   self.assertEqual(self.run_remote('prepare')['state'],'not_running')
   self.ns['change'].assert_not_called();self.ns['limp'].assert_not_called()
 def test_stop_order(self):
  self.ns['states']=Mock(side_effect=[states(SERVICES),states()]);order=[]
  self.ns['change'].side_effect=lambda verb,name:order.append((verb,name))
  self.ns['limp'].side_effect=lambda path,relax:order.append(('relax',relax))
  self.run_remote('prepare')
  self.assertEqual(order,[('stop','padd'),('stop','netpadd'),('stop','openchicken-agent'),('relax',True),('stop','robotd')])
 def test_relax_failure_keeps_robotd(self):
  self.ns['states']=Mock(return_value=states(('robotd',)));self.ns['limp'].side_effect=RuntimeError('not Limp')
  with self.assertRaisesRegex(RuntimeError,'not Limp'):self.run_remote('prepare')
  self.ns['change'].assert_not_called()
 def test_restore_only_previous_services(self):
  self.ns['states']=Mock(side_effect=[states(),states(('robotd','openchicken-agent'))])
  self.run_remote('restore',['robotd','openchicken-agent'])
  self.assertEqual([c.args for c in self.ns['change'].call_args_list],[('start','robotd'),('start','openchicken-agent')])
  self.ns['limp'].assert_called_once_with('/run/robotd/robotd.sock',False)
 def test_inactive_robotd_skips_relax(self):
  self.ns['states']=Mock(side_effect=[states(('padd',)),states()]);self.run_remote('prepare')
  self.ns['change'].assert_called_once_with('stop','padd');self.ns['limp'].assert_not_called()
 def test_restore_waits_for_socket_then_confirms_limp(self):
  ns={};exec(REMOTE,ns)
  sock=MagicMock();sock.__enter__.return_value=sock
  sock.connect.side_effect=[FileNotFoundError(),ConnectionRefusedError(),None]
  stream=sock.makefile.return_value
  stream.readline.return_value=b'{"method":"robot.state","params":{"enabled":false,"bringup":"Limp"}}\n'
  with patch('socket.socket',return_value=sock),patch('time.sleep') as sleep:
   ns['limp']('/run/robotd/robotd.sock',False)
  self.assertEqual(sock.connect.call_count,3);self.assertEqual(sleep.call_count,2)
  self.assertIn(b'robot.subscribe',stream.write.call_args.args[0])
  self.assertNotIn(b'robot.relax',stream.write.call_args.args[0])
 def test_missing_socket_times_out_without_starting_producers(self):
  ns={};exec(REMOTE,ns);ns['states']=Mock(return_value=states());ns['change']=Mock()
  sock=MagicMock();sock.__enter__.return_value=sock;sock.connect.side_effect=FileNotFoundError()
  with patch('socket.socket',return_value=sock),patch('time.monotonic',side_effect=[0,11]):
   with self.assertRaisesRegex(RuntimeError,'socket is not ready'):ns['run']('restore','/run/robotd/robotd.sock',['robotd','padd','openchicken-agent'])
  ns['change'].assert_called_once_with('start','robotd')
  sock.makefile.assert_not_called()

class DossierTests(IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.registry=RobotRegistry(Path(self.tmp.name)/'robots.json')
  data=self.registry.change(dict(action='save',revision=0,robot=dict(robot_id='fixture',name='Fixture',hostname='fixture',address='192.0.2.2',ssh_user='robot',ssh_port=22,state_port=5557,control_port=5558,robot_public_key='',notes='')))
  self.row=data['robots'][0];self.checks=SshChecks(self.registry);self.jobs=ManagementJobs(self.checks);self.console=SimpleNamespace(maintenance_robots=set(),runtime_owners={'fixture':'old-window'});self.runtime=RuntimeMaintenance(self.jobs,self.console)
 async def asyncTearDown(self):
  await self.jobs.close(None);await self.checks.close(None);self.tmp.cleanup()
 def job(self,operation):
  preview=self.runtime.preview(self.row['id'],operation)
  return dict(id='c'*32,operation=operation,detail=preview['detail'],**preview['context'])
 async def test_first_boot_record(self):
  session=SimpleNamespace(ssh=AsyncMock(side_effect=[dict(active=[],services=states()),dict(state='not_running',changed=[],services=states())]))
  job=self.job('runtime_prepare');await self.runtime.execute(job,session)
  self.assertFalse(job['mutation_started']);self.assertIn('fixture',self.console.maintenance_robots);self.assertNotIn('fixture',self.console.runtime_owners)
  self.assertEqual(self.jobs.row(self.row['id'])['runtime_maintenance']['restore_services'],[])
 async def test_repeat_prepare_and_restore(self):
  active=['robotd','padd'];session=SimpleNamespace(ssh=AsyncMock(side_effect=[dict(active=active,services=states(active)),dict(state='stopped',services=states()),dict(active=[],services=states()),dict(state='not_running',services=states())]))
  await self.runtime.execute(self.job('runtime_prepare'),session);await self.runtime.execute(self.job('runtime_prepare'),session)
  self.assertEqual(set(self.jobs.row(self.row['id'])['runtime_maintenance']['restore_services']),set(active))
  session.ssh.side_effect=[dict(active=[],services=states()),dict(state='restored',services=states(active))]
  await self.runtime.execute(self.job('runtime_restore'),session);self.assertNotIn('fixture',self.console.maintenance_robots)
 async def test_partial_failure_preserves_recovery(self):
  session=SimpleNamespace(ssh=AsyncMock(side_effect=[dict(active=['robotd','padd'],services=states(('robotd','padd'))),RuntimeError('relax failed')]))
  with self.assertRaisesRegex(RuntimeError,'relax failed'):await self.runtime.execute(self.job('runtime_prepare'),session)
  saved=self.jobs.row(self.row['id'])['runtime_maintenance'];self.assertEqual(saved['state'],'failed');self.assertEqual(saved['restore_services'],['robotd','padd']);self.assertIn('fixture',self.console.maintenance_robots)
 async def test_restore_refuses_missing_record(self):
  session=SimpleNamespace(ssh=AsyncMock(return_value=dict(active=[],services=states())))
  with self.assertRaisesRegex(ValueError,'No matching'):await self.runtime.execute(self.job('runtime_restore'),session)

class ControlGateTests(IsolatedAsyncioTestCase):
 async def test_other_windows_cannot_send_control_during_maintenance(self):
  from host.server import Console
  console=Console.__new__(Console);console.maintenance_robots={'fixture'}
  console.connections={'fixture':SimpleNamespace(readonly=False,runtime=True)}
  console.runtime_command=AsyncMock(return_value={'accepted':True})
  with self.assertRaisesRegex(ValueError,'commissioning'):
   await console.command('other-window',dict(robot_id='fixture',type='drive'),{})
  console.runtime_command.assert_not_called()
  await console.command('other-window',dict(robot_id='fixture',type='relax'),{})
  console.runtime_command.assert_awaited_once()
