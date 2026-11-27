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
        self.assertEqual(names, ['get_status', 'stop', 'sound', 'nod', 'shake_head', 'look', 'tilt_head', 'walk', 'turn',
                                 'dance', 'happy', 'greet', 'do_skill', 'perform'])
        for tool in tools():
            self.assertEqual(tool['type'], 'function')
            self.assertEqual(tool['function']['parameters']['type'], 'object')
        step = tools()[-1]['function']['parameters']['properties']['steps']['items']
        self.assertEqual(set(step['properties']), {'seconds', 'walk', 'head', 'body', 'mouth', 'sound', 'skill'})
        self.assertIn('只会鸡叫', instructions(False, False))
        self.assertIn('用中文说话', instructions(True, False))
        self.assertIn('没有允许你做动作', instructions(True, False))
        self.assertIn('perform', instructions(False, True))
        self.assertIn('当前状态：坐着', instructions(True, True, '坐着'))

    async def test_console_refusal_is_relayed(self):
        agent = self.agent(session=Session(fail='其他窗口正在操控'))  # owner checks live in the console
        self.assertEqual(await agent.call('sound', '{"kind":"crow"}'), '拒绝：机器人不接受这条指令：其他窗口正在操控')

    async def test_without_voice_control_only_sound(self):
        agent = self.agent(control=False)
        for name, args in [('nod', {}), ('perform', dict(steps=[dict(seconds=1)])), ('do_skill', dict(skill='kick_left'))]:
            self.assertIn('允许语音控制', await agent.call(name, json.dumps(args)))
        self.assertEqual(await agent.call('sound', '{"kind":"crow"}'), '已鸡鸣一声')
        message = self.session.sent[-1]
        self.assertEqual((message['type'], message['payload']['actions']), ('pad_command', ['chirp']))
        self.assertNotIn('reply', message)  # one-shot commands keep their reply
        self.assertGreater(agent.sound_until, time.monotonic())  # the mic is muted while it crows

    async def test_nod_streams_head_frames_then_rests(self):
        agent = self.agent()
        started = time.monotonic()
        result = await agent.call('nod', '{"times": 1}')
        self.assertTrue(result.startswith('已开始：点头 1 次'), result)
        self.assertLess(time.monotonic() - started, .05)  # replies at once; runs in the background
        await self.wait_idle(agent)
        frames = [m['payload'] for m in self.session.sent]
        self.assertTrue(all(m['type'] == 'pad_input' and m['reply'] is False for m in self.session.sent))
        self.assertGreater(frames[0]['head']['head_pitch'], 1)  # nodding down: the robot's + is nose-down
        self.assertLess(frames[-2]['head']['head_pitch'], 0)
        self.assertEqual((frames[0]['version'], frames[0]['sha256']), ('openchicken-xbox-v3', 'abc'))
        self.assertEqual(frames[-1]['head'], voice_agent.ZERO_HEAD)
        self.assertTrue(neutral(frames[-1]))  # ends at rest

    async def test_perform_runs_steps_in_order_with_sounds_and_skills(self):
        agent = self.agent()
        plan = dict(steps=[dict(seconds=.1, head=dict(pitch=9), sound='crow'),
                           dict(seconds=.1, walk=dict(vx=9, vyaw=-.5), mouth=.5),
                           dict(seconds=.1, skill='kick_left')])
        with mock.patch.object(voice_agent, 'SKILL_SECONDS', .1):
            result = await agent.call('perform', json.dumps(plan))
            self.assertIn('编排 3 步', result)
            await self.wait_idle(agent)
        sent = [(m['type'], m['payload']) for m in self.session.sent]
        self.assertEqual(sent[0], ('pad_command', dict(actions=['chirp'], version='openchicken-xbox-v3', sha256='abc')))
        self.assertEqual(sent[1][1]['head']['head_pitch'], -2.5)  # clamped to full stick, sign flipped
        walking = [p for k, p in sent if k == 'pad_input' and p['velocity']['vx']]
        self.assertEqual(walking[0]['velocity'], dict(vx=.4, vy=0., vyaw=-.5))
        self.assertEqual(walking[0]['mouth'], .5)
        kick = [i for i, (k, p) in enumerate(sent) if k == 'pad_command' and p['actions'] == ['kick_left']]
        self.assertEqual(len(kick), 1)
        self.assertTrue(all(k == 'pad_command' or 'head' in p for k, p in sent[kick[0]:]))  # no frames during the skill
        self.assertTrue(neutral(sent[-1][1]))

    async def test_plan_limits(self):
        agent = self.agent()
        long = dict(steps=[dict(seconds=5)] * 5)
        self.assertIn('超过', await agent.call('perform', json.dumps(long)))
        self.assertIn('参数错误', await agent.call('perform', json.dumps(dict(steps=[dict(seconds=1, skill='fly')]))))
        self.assertIn('参数错误', await agent.call('look', '{"direction": "behind"}'))
        self.assertIn('没有这个工具', await agent.call('fly', '{}'))
        self.assertEqual(self.session.sent, [])
        await agent.call('turn', '{"degrees": 360}')
        self.assertAlmostEqual(sum(step['seconds'] for step in agent.plan), 6.2832 / voice_agent.TURN_RATE, places=2)
        self.assertTrue(all(step['seconds'] <= voice_agent.STEP_SECONDS for step in agent.plan))
        self.assertTrue(all(step['walk']['vyaw'] > 0 for step in agent.plan))
        agent.cancel('test')

    async def test_new_motion_replaces_old_and_sound_layers_on_top(self):
        agent = self.agent()
        await agent.call('walk', '{"direction": "forward", "seconds": 3}')
        walking = agent.task
        await agent.call('look', '{"direction": "left", "seconds": 0.3}')
        self.assertIsNot(agent.task, walking)  # replaced
        looking = agent.task
        await agent.call('sound', '{"kind": "wheee", "seconds": 0.4}')
        self.assertIs(agent.task, looking)  # layered, not replaced
        await self.wait_idle(agent)
        frames = [m['payload'] for m in self.session.sent if m['type'] == 'pad_input']
        self.assertTrue(any(f['wheee'] and f['head']['head_yaw'] > 1 for f in frames))
        self.assertFalse(frames[-1]['wheee'])
        self.assertTrue(walking.cancelled() or walking.done())

    async def test_person_cancels_and_idle_frames_are_swallowed(self):
        agent = self.agent()
        self.assertTrue(agent.human_input('browser', dict(type='pad_input', payload=pad({}))))  # nothing running
        await agent.call('dance', '{}')
        self.assertFalse(agent.human_input('browser', dict(type='pad_input', payload=pad({}))))
        self.assertTrue(agent.human_input('browser', dict(type='heartbeat')))
        self.assertTrue(agent.active())
        self.assertTrue(agent.human_input('browser', dict(type='pad_input', payload=pad(dict(velocity=dict(vx=.2, vy=0, vyaw=0))))))
        await asyncio.sleep(0)
        self.assertFalse(agent.active())
        self.assertEqual(agent.last, '人工操作接管')
        for kind in ('drive', 'estop', 'relax', 'release', 'pad_command'):
            await agent.call('walk', '{"direction": "forward"}')
            agent.human_input('browser', dict(type=kind, payload={}))
            await asyncio.sleep(0)
            self.assertFalse(agent.active(), kind)

    async def test_lost_control_stops_the_loop(self):
        agent = self.agent(session=Session(fail='请先接管控制'))
        await agent.call('walk', '{"direction": "forward"}')
        await self.wait_idle(agent)
        self.assertEqual(agent.error, '请先接管控制')
        self.assertEqual(agent.plan, [])

    async def test_authorize_requires_holding_control(self):
        agent = self.agent(control=False)
        with self.assertRaisesRegex(ValueError, '接管控制'):
            agent.authorize(Session('other'), True)
        agent.authorize(self.session, True)
        self.assertTrue(agent.control)

    async def test_stop_status_and_summary(self):
        agent = self.agent()
        await agent.call('look', '{"direction": "up", "seconds": 3}')
        status = json.loads(await agent.call('get_status', ''))
        self.assertIn('已站起并使能', status['状态'])
        self.assertEqual(status['正在执行'], '看向 up')
        self.assertEqual(await agent.call('stop', ''), '已停止')
        self.assertFalse(agent.active())
        self.assertEqual(self.session.sent[-1]['payload']['head'], voice_agent.ZERO_HEAD)
        self.assertIn('JSON', await agent.call('nod', 'not json'))
        self.assertIn('策略未使能', self.agent(dict(READY, enabled=False, bringup='Limp')).summary())
        self.assertIn('坐着', self.agent(dict(READY, seated=True)).summary())
        self.assertIn('没有人接管控制', self.agent(owner='someone-else').summary())


if __name__ == '__main__':
    unittest.main()
