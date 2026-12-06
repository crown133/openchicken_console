"""Missing hardware remains observable; no real hardware or control calls."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agent.runtime_agent import RuntimeAgent
from host.server import Console
from protocol.runtime import snapshot
from test_runtime import NAMES, frame


HEALTH = dict(healthy=False, degraded=True, reason='servos not answering',
              bus=dict(missing=[10, 11], startup_failures=3), control_loop=dict(ticks=0))


class DiagnosticMappingTests(unittest.TestCase):
    def state(self, connected=False, health=None):
        head = dict(t_ns=time.monotonic_ns(), quat=[1., 0., 0., 0.],
                    gyro=[1., 2., 3.], accel=[0., 0., 9.8], temp_c=28.)
        return snapshot('robot', 'boot', 1, time.monotonic(), frame(),
                        {'joint_names': NAMES}, HEALTH if health is None else health,
                        {}, head, {'cpu_temp': 42., 'cpu_percent': 12.}, connected, True)

    def test_no_state_keeps_diagnostics_and_independent_sensors(self):
        state = self.state()
        self.assertEqual(state['runtime_health'], HEALTH)
        self.assertEqual(state['runtime_status'], 'disconnected')
        self.assertEqual(state['system']['cpu_temp'], 42.)
        self.assertTrue(state['head_imu']['valid'])
        self.assertEqual(state['head_imu']['temperature_c'], 28.)
        self.assertIsNone(state['imu'])
        self.assertIsNone(state['bringup'])
        self.assertIsNone(state['enabled'])
        for joint in state['joints']:
            self.assertFalse(joint['valid'])
            for field in ('position', 'velocity', 'current_ma', 'temperature', 'requested', 'submitted', 'error'):
                self.assertIsNone(joint[field], field)

    def test_partial_joint_feedback_preserves_only_valid_measurements(self):
        sample = frame()
        sample['joint_feedback_valid'][10] = False
        state = snapshot('robot', 'boot', 1, time.monotonic(), sample,
                         {'joint_names': NAMES}, HEALTH, {}, None, {}, True, True)
        self.assertFalse(state['joints'][0]['valid'])
        self.assertIsNone(state['joints'][0]['current_ma'])
        self.assertIsNone(state['joints'][0]['submitted'])
        self.assertTrue(state['joints'][1]['valid'])
        self.assertEqual(state['joints'][1]['position'], 11)
        self.assertEqual(state['joints'][1]['current_ma'], 10.)

    def test_unavailable_health_does_not_erase_local_cpu_sensor(self):
        state = self.state(health={'cpu_temp_c': None})
        self.assertEqual(state['system']['cpu_temp'], 42.)
        self.assertIsNone(self.state(health={})['runtime_health'])

    def test_online_tracks_telemetry_even_without_runtime_state(self):
        with tempfile.TemporaryDirectory() as directory:
            console = Console(record_root=Path(directory), demos=0)
            conn = SimpleNamespace(state=self.state(), received_at=time.monotonic(),
                                   timeout=.5, runtime=True, readonly=None, dropped=0,
                                   robot_id='robot', control_status=lambda: 'disconnected')
            console.connections['robot'] = conn
            try:
                state = console.frame('browser')['robots'][0]
                self.assertTrue(state['online'])
                self.assertEqual(state['runtime_status'], 'disconnected')
                self.assertEqual(state['runtime_health']['bus']['missing'], [10, 11])
                conn.received_at -= 1
                self.assertFalse(console.frame('browser')['robots'][0]['online'])
                conn.received_at = time.monotonic()
                conn.state = self.state(connected=True, health={'healthy': True})
                self.assertTrue(console.frame('browser')['robots'][0]['online'])
                self.assertEqual(console.frame('browser')['robots'][0]['bringup'], 'Ready')
            finally:
                console.context.term()


class HealthPollingTests(unittest.IsolatedAsyncioTestCase):
    async def poll(self, health_error=False, policy_error=False):
        agent = RuntimeAgent.__new__(RuntimeAgent)
        agent.robot_socket = 'unused'
        agent.config = {}
        agent.probe = Mock()
        agent.probe.sample.side_effect = lambda temperature=True: {'cpu_temp': 42. if temperature else None}
        agent.health = HEALTH
        calls = []

        async def call(method):
            calls.append(method)
            if method == 'robot.health':
                if health_error:
                    raise OSError('socket unavailable')
                return HEALTH
            if policy_error:
                raise ValueError('policies unavailable')
            return {}

        rpc = SimpleNamespace(call=call, close=AsyncMock())
        with patch('agent.runtime_agent.Rpc', return_value=rpc), \
             patch('agent.runtime_agent.load_profile', return_value={}), \
             patch('agent.runtime_agent.asyncio.sleep', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await agent.slow()
        self.assertTrue(set(calls) <= {'robot.health', 'robot.policies', 'robot.skills'})
        self.assertEqual(agent.system['cpu_temp'], 42.)
        return agent

    async def test_policy_error_does_not_clear_diagnostic_result(self):
        agent = await self.poll(policy_error=True)
        self.assertEqual(agent.health, HEALTH)
        self.assertEqual(agent.policies, {})

    async def test_failed_health_query_clears_old_diagnostics(self):
        agent = await self.poll(health_error=True)
        self.assertEqual(agent.health, {})


if __name__ == '__main__':
    unittest.main()
