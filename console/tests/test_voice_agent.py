"""Model tool calls → pad frames through the authorising browser's session; arbitration with people."""
import asyncio
import json
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host import voice_agent
from host.voice_agent import Agent, instructions, neutral, tools

PROFILE = dict(version='openchicken-xbox-v3', sha256='abc', parameters=dict(
    pad_body=dict(z_min=-.025, z_max=.01, pitch_max=.2618, roll_max=.2618)))
READY = dict(bringup='Ready', enabled=True, seated=False, action=None, pad_profile=PROFILE, system=dict(voltage=7.6))


class Conn:
    def __init__(self, state):
        self.state = state


class Console:
    def __init__(self, state, owner='browser'):
        self.connections = {'r1': Conn(dict(state))}
        self.runtime_owners = {'r1': owner} if owner else {}


class Session:
    def __init__(self, owner='browser', fail=None):
        self.owner, self.sent, self.fail = owner, [], fail

    async def command(self, message):
        if self.fail:
            raise ValueError(self.fail)
        self.sent.append(message)
        return dict(accepted=True)


def pad(payload, **extra):
    return dict(dict(velocity=dict(vx=0., vy=0., vyaw=0.), mouth=0., wheee=False, crow=False), **payload, **extra)


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = mock.patch.object(voice_agent, 'TICK', .02)
        patcher.start()
        self.addCleanup(patcher.stop)

    def agent(self, state=READY, owner='browser', control=True, session=None):
        self.session = session or Session()
        agent = Agent(Console(state, owner), 'r1', self.session)
        agent.control = control
        return agent

    async def wait_idle(self, agent):
        await asyncio.wait_for(agent.task, 3)

    def test_tool_schema_and_persona(self):
        names = [t['function']['name'] for t in tools()]
        self.assertEqual(names, ['get_status', 'stop', 'sound', 'walk', 'look', 'body_pose', 'mouth', 'do_skill'])
        for tool in tools():
            self.assertEqual(tool['type'], 'function')
            self.assertEqual(tool['function']['parameters']['type'], 'object')
        self.assertIn('只会鸡叫', instructions(False, False))
        self.assertIn('用中文说话', instructions(True, False))
        self.assertIn('没有允许你做动作', instructions(True, False))
        self.assertIn('可以用工具控制身体', instructions(False, True))

    async def test_console_refusal_is_relayed(self):
        agent = self.agent(session=Session(fail='其他窗口正在操控'))  # owner checks live in the console
        self.assertEqual(await agent.call('sound', '{"kind":"crow"}'), '拒绝：机器人不接受这条指令：其他窗口正在操控')

    async def test_without_voice_control_only_sound(self):
        agent = self.agent(control=False)
        self.assertIn('允许语音控制', await agent.call('walk', json.dumps(dict(vx=.1, seconds=1))))
        self.assertIn('允许语音控制', await agent.call('do_skill', json.dumps(dict(skill='kick_left'))))
        self.assertEqual(await agent.call('sound', '{"kind":"crow"}'), '已鸡鸣一声')
        message = self.session.sent[-1]
        self.assertEqual((message['type'], message['payload']['actions']), ('pad_command', ['chirp']))
        self.assertNotIn('reply', message)  # one-shot commands keep their reply

    async def test_walk_streams_pad_frames_then_rests(self):
        agent = self.agent()
        started = time.monotonic()
        result = await agent.call('walk', json.dumps(dict(vx=.2, vyaw=-.3, seconds=.3)))
        self.assertTrue(result.startswith('已开始：行走'))
        self.assertLess(time.monotonic() - started, .05)  # replies at once; runs in the background
        await self.wait_idle(agent)
        frames = [m['payload'] for m in self.session.sent]
        self.assertTrue(all(m['type'] == 'pad_input' and m['reply'] is False for m in self.session.sent))
        self.assertGreaterEqual(len(frames), 5)
        self.assertEqual(frames[0]['velocity'], dict(vx=.2, vy=0., vyaw=-.3))
        self.assertEqual((frames[0]['version'], frames[0]['sha256']), ('openchicken-xbox-v3', 'abc'))
        self.assertTrue(neutral(frames[-1]))  # ends at rest

    async def test_ranges_are_clamped(self):
        agent = self.agent()
        await agent.call('walk', json.dumps(dict(vx=5, vy=-5, vyaw=9, seconds=99)))
        value, until = agent.channels['velocity']
        self.assertEqual(value, dict(vx=.4, vy=-.3, vyaw=1.))
        self.assertLessEqual(until - time.monotonic(), voice_agent.WALK_SECONDS)
        await agent.call('look', json.dumps(dict(head_yaw=3, head_pitch=-3, seconds=.2)))
        head = agent.channels['head'][0]  # clamped to full stick; the model's 'look down' is robot nose-down +
        self.assertEqual((head['head_yaw'], head['head_pitch'], head['neck_pitch']), (2.5, 2.5, 0.))
        agent.cancel('test')

    async def test_new_walk_replaces_old_and_look_recentres(self):
        agent = self.agent()
        await agent.call('walk', json.dumps(dict(vx=.1, seconds=2)))
        task = agent.task
        await agent.call('walk', json.dumps(dict(vx=-.1, seconds=.2)))
        await agent.call('look', json.dumps(dict(head_yaw=.3, seconds=.2)))
        self.assertIs(agent.task, task)  # one loop, channels replaced
        await self.wait_idle(agent)
        self.assertEqual(self.session.sent[0]['payload']['velocity']['vx'], -.1)
        last = self.session.sent[-1]['payload']
        self.assertEqual(last['head'], voice_agent.ZERO_HEAD)

    async def test_person_cancels_and_idle_frames_are_swallowed(self):
        agent = self.agent()
        self.assertTrue(agent.human_input('browser', dict(type='pad_input', payload=pad({}))))  # nothing running
        await agent.call('walk', json.dumps(dict(vx=.1, seconds=2)))
        self.assertFalse(agent.human_input('browser', dict(type='pad_input', payload=pad({}))))
        self.assertTrue(agent.human_input('browser', dict(type='heartbeat')))
        self.assertTrue(agent.active())
        self.assertTrue(agent.human_input('browser', dict(type='pad_input', payload=pad(dict(velocity=dict(vx=.2, vy=0, vyaw=0))))))
        await asyncio.sleep(0)
        self.assertFalse(agent.active())
        self.assertEqual(agent.last, '人工操作接管')
        for kind in ('drive', 'estop', 'relax', 'release', 'pad_command'):
            await agent.call('walk', json.dumps(dict(vx=.1, seconds=2)))
            agent.human_input('browser', dict(type=kind, payload={}))
            await asyncio.sleep(0)
            self.assertFalse(agent.active(), kind)

    async def test_lost_control_stops_the_loop(self):
        agent = self.agent(session=Session(fail='请先接管控制'))
        await agent.call('walk', json.dumps(dict(vx=.1, seconds=2)))
        await self.wait_idle(agent)
        self.assertEqual(agent.error, '请先接管控制')
        self.assertEqual(agent.channels, {})

    async def test_authorize_requires_holding_control(self):
        agent = self.agent(control=False)
        with self.assertRaisesRegex(ValueError, '接管控制'):
            agent.authorize(Session('other'), True)
        agent.authorize(self.session, True)
        self.assertTrue(agent.control)

    async def test_stop_and_status(self):
        agent = self.agent()
        await agent.call('look', json.dumps(dict(head_yaw=.2, seconds=3)))
        status = json.loads(await agent.call('get_status', ''))
        self.assertEqual((status['站立'], status['允许做动作'], status['正在执行']), ('Ready', True, ['head']))
        self.assertEqual(await agent.call('stop', ''), '已停止')
        self.assertFalse(agent.active())
        self.assertEqual(self.session.sent[-1]['payload']['head'], voice_agent.ZERO_HEAD)
        self.assertIn('JSON', await agent.call('walk', 'not json'))


if __name__ == '__main__':
    unittest.main()
