"""Console-owned Qwen session: start / pause / stop and the live transcript in the frame."""
import asyncio
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from host.server import Console
from host import voice_agent
from host.voice_assistant import VoiceAssistant
from test_qwen_voice import FakeQwen, MIC, delta
from test_voice_out import VoiceFixture, endpoint

# A live microphone: one 100 ms chunk every 100 ms until terminated.
STREAM = 'import sys,time\nwhile True:sys.stdout.buffer.write(bytes([5])*3200);sys.stdout.flush();time.sleep(.1)'


class VoiceAssistantTests(VoiceFixture):
    async def serve(self, script, mic=MIC):
        self.fake = FakeQwen(script)
        app = web.Application()
        app.router.add_get('/realtime', self.fake.handler)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        port = int(endpoint().rsplit(':', 1)[1])
        await web.TCPSite(self.runner, '127.0.0.1', port).start()
        self.console = Console(record_root=self.out / 'records', demos=0, readonly=self.host_config)
        return VoiceAssistant(self.console, mic_command=[sys.executable, '-c', mic],
                              url='ws://127.0.0.1:%d/realtime' % port, credentials=self.out / 'absent.json')

    async def asyncTearDown(self):
        if hasattr(self, 'assistant'):
            await self.assistant.stop()
        if hasattr(self, 'runner'):
            await self.runner.cleanup()
        if hasattr(self, 'console'):
            self.console.context.destroy(linger=0)
        await super().asyncTearDown()

    async def test_model_is_told_when_the_robot_state_changes(self):
        self.assistant = await self.serve([])
        sent = []
        class Talk:
            async def set_speech(self, speech, instructions):
                sent.append(instructions)
        class Agent:
            control, text = True, '机器人坐着'
            def summary(self):
                return self.text
        self.assistant.talk, self.assistant.agent = Talk(), Agent()
        self.assistant.instructions()
        with mock.patch.object(asyncio, 'sleep', side_effect=[None, None, asyncio.CancelledError]):
            self.assistant.agent.text = '机器人已站起并使能'
            with self.assertRaises(asyncio.CancelledError):
                await self.assistant.watch()
        self.assertEqual(len(sent), 1)  # once per change, not every tick
        self.assertIn('当前状态：机器人已站起并使能', sent[0])
        self.assistant.talk = self.assistant.agent = None

    async def test_requires_key_and_audio_endpoint(self):
        self.assistant = await self.serve([])
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIn('api_key', self.assistant.status()['missing'])
            with self.assertRaisesRegex(ValueError, 'api_key'):
                await self.assistant.start(self.host_config['robot_id'])
        with mock.patch.dict(os.environ, DASHSCOPE_API_KEY='k'):
            with self.assertRaisesRegex(ValueError, 'audio_endpoint'):
                await self.assistant.start('other-robot')

    async def test_live_transcript_pause_resume_and_stop(self):
        voice = await self.start()
        reply = b'\x11' * 9600
        self.assistant = await self.serve([
            dict(type='conversation.item.input_audio_transcription.delta', text='你', stash='好'),
            'pause',
            dict(type='conversation.item.input_audio_transcription.completed', transcript='你好'),
            dict(type='response.audio_transcript.delta', delta='咯咯'), delta('r1', reply),
            'pause',
            dict(type='response.audio_transcript.delta', delta='，你好'),
            'pause',
            dict(type='response.audio.done', response_id='r1'),
            dict(type='response.audio_transcript.done', transcript='咯咯，你好'),
            *['pause'] * 10])
        seen = []
        async def watch():
            while True:
                status = self.assistant.status()
                seen.append((status['state'], status['partial']['you'], status['partial']['robot']))
                await asyncio.sleep(.02)
        watcher = asyncio.create_task(watch())
        (await self.link()).close()
        with mock.patch.dict(os.environ, DASHSCOPE_API_KEY='k'):
            started = await self.assistant.start(self.host_config['robot_id'])
            self.assertEqual(started['state'], 'connecting')
            with self.assertRaisesRegex(ValueError, '已在进行'):
                await self.assistant.start(self.host_config['robot_id'])
        await self.until(lambda: [t['text'] for t in self.assistant.transcript] == ['你好', '咯咯，你好'])
        await self.until(lambda: voice.status['played_bytes'] == len(reply) and voice.proc is None)
        watcher.cancel()
        self.assertIn(('listening', '你好', ''), seen)
        self.assertTrue(any(robot == '咯咯，你好' for _, _, robot in seen))
        self.assertEqual(self.assistant.status()['partial'], dict(you='', robot=''))
        json.dumps(self.console.frame('browser')['voice'])  # frame stays serialisable

        await self.assistant.pause(True)
        self.assertEqual(self.assistant.status()['state'], 'paused')
        self.assertTrue(self.assistant.talk.paused)
        await self.assistant.pause(False)
        self.assertIn(self.assistant.status()['state'], ('listening', 'speaking'))
        stopped = await self.assistant.stop()
        self.assertEqual(stopped['state'], 'idle')
        self.assertTrue(self.assistant.task.done())

    async def test_paused_session_keeps_robot_quiet(self):
        voice = await self.start()
        self.assistant = await self.serve(['pause', 'pause', delta('r1', b'\x22' * 9600),
                                           dict(type='response.audio.done', response_id='r1'), *['pause'] * 5],
                                          mic=STREAM)
        (await self.link()).close()
        with mock.patch.dict(os.environ, DASHSCOPE_API_KEY='k'):
            await self.assistant.start(self.host_config['robot_id'])
        await self.until(lambda: self.assistant.talk is not None)
        await self.assistant.pause(True)
        await asyncio.sleep(1.2)
        self.assertEqual(voice.status['played_bytes'], 0)
        tail = self.fake.audio[-3200:]
        self.assertEqual(tail, bytes(3200))  # paused mic uploads silence


    async def test_chicken_mode_by_default_then_speech_and_control_switches(self):
        await self.start()
        self.assistant = await self.serve([*['pause'] * 12], mic=STREAM)
        (await self.link()).close()
        class Session:
            owner = 'browser'
        with mock.patch.dict(os.environ, DASHSCOPE_API_KEY='k'):
            await self.assistant.start(self.host_config['robot_id'], session=Session(), voice='Momo')
        await self.until(lambda: self.assistant.talk is not None)
        session = self.fake.update['session']
        self.assertEqual(session['modalities'], ['text'])
        self.assertEqual(session['audio']['output']['voice'], 'Momo')
        self.assertIn('只会鸡叫', session['instructions'])
        self.assertEqual(len(session['tools']), len(voice_agent.tools()))
        status = self.assistant.status()
        self.assertEqual((status['speech'], status['voice'], status['agent']['control']), (False, 'Momo', False))

        await self.assistant.set_speech(True)
        await self.until(lambda: any(e.get('session', {}).get('modalities') == ['text', 'audio'] for e in self.fake.events[1:]))
        with self.assertRaisesRegex(ValueError, '接管控制'):
            await self.assistant.set_control(Session(), True)  # this browser does not hold control
        self.console.runtime_owners[self.host_config['robot_id']] = 'browser'
        await self.assistant.set_control(Session(), True)
        await self.until(lambda: any('可以用工具控制身体' in e.get('session', {}).get('instructions', '') for e in self.fake.events[1:]))
        await self.assistant.stop()
        with mock.patch.dict(os.environ, DASHSCOPE_API_KEY='k'), self.assertRaisesRegex(ValueError, '音色'):
            await self.assistant.start(self.host_config['robot_id'], voice='Someone Famous')


if __name__ == '__main__':
    unittest.main()
