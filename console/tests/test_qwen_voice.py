"""Qwen realtime client against a fake realtime server; robot side is the real VoiceOut."""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from host import qwen_voice
from test_voice_out import VoiceFixture, endpoint

# Five 100 ms chunks of a recognisable pattern, then stay open like a real microphone.
MIC = 'import sys,time\nfor i in range(5):sys.stdout.buffer.write(bytes([i+1])*3200)\nsys.stdout.flush();time.sleep(30)'


def tone(amplitude, samples=1600):
    """100 ms of a 440 Hz sine at `amplitude` of full scale, s16le."""
    import array, math
    return array.array('h', (int(amplitude * 32767 * math.sin(2 * math.pi * 440 * i / 16000))
                             for i in range(samples))).tobytes()


class FakeQwen:
    def __init__(self, script):
        self.script, self.headers, self.update, self.audio, self.events = script, None, None, b'', []

    async def handler(self, request):
        self.headers = dict(request.headers)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json(dict(type='session.created', session={}))
        async for message in ws:
            event = json.loads(message.data)
            if event['type'] != 'input_audio_buffer.append':
                self.events.append(event)
            if event['type'] == 'session.update' and self.update is None:
                self.update = event
                await ws.send_json(dict(type='session.updated', session={}))
            elif event['type'] == 'input_audio_buffer.append':
                self.audio += base64.b64decode(event['audio'])
                if len(self.audio) == 5 * 3200:
                    self.player = asyncio.create_task(self.play(ws))  # keep reading the client meanwhile
        return ws

    async def play(self, ws):
        for item in self.script:
            if item == 'pause':
                await asyncio.sleep(.3)
            else:
                await ws.send_json(item)
        await ws.close()


def delta(response, pcm):
    return dict(type='response.audio.delta', response_id=response, delta=base64.b64encode(pcm).decode())


class QwenVoiceTests(VoiceFixture):
    async def converse(self, script, *extra):
        fake = FakeQwen(script)
        app = web.Application()
        app.router.add_get('/realtime', fake.handler)
        runner = web.AppRunner(app)
        await runner.setup()
        port = int(endpoint().rsplit(':', 1)[1])
        await web.TCPSite(runner, '127.0.0.1', port).start()
        config = self.out / 'host.json'
        config.write_text(json.dumps(self.host_config))
        args = qwen_voice.parser().parse_args(['--robot-config', str(config), '--url', 'ws://127.0.0.1:%d/realtime' % port,
                                               '--credentials', str(self.out / 'absent.json'), *extra])
        args.mic_command = [sys.executable, '-c', MIC]
        logs = []
        (await self.link()).close()  # robot endpoint is up before the conversation starts
        with mock.patch.dict(os.environ, DASHSCOPE_API_KEY='test-key'):
            await asyncio.wait_for(qwen_voice.run(args, lambda kind, text: logs.append(kind + ': ' + text)), 15)
        await runner.cleanup()
        return fake, logs

    async def test_conversation_reaches_robot_speaker(self):
        voice = await self.start()
        reply = [b'\x10' * 4800, b'\x20' * 4800]
        fake, logs = await self.converse([
            dict(type='input_audio_buffer.speech_started'),
            dict(type='conversation.item.input_audio_transcription.completed', transcript='你好'),
            delta('r1', reply[0]), delta('r1', reply[1]),
            dict(type='response.audio.done', response_id='r1'),
            dict(type='response.audio_transcript.done', transcript='咯咯，你好！'), 'pause'])
        self.assertEqual(fake.headers['Authorization'], 'Bearer test-key')
        session = fake.update['session']
        self.assertEqual(session['audio']['input']['format']['sample_rate'], 16000)
        self.assertEqual(session['audio']['output']['format']['sample_rate'], 24000)
        self.assertEqual(session['turn_detection']['type'], 'server_vad')
        self.assertEqual(fake.audio, b''.join(bytes([i + 1]) * 3200 for i in range(5)))
        await self.until(lambda: voice.status['played_bytes'] == 9600 and voice.proc is None)
        self.assertEqual([p.read_bytes() for p in self.files()], [b''.join(reply)])
        self.assertIn('you: 你好', logs)
        self.assertIn('robot: 咯咯，你好！', logs)

    async def test_user_speech_cuts_robot_playback(self):
        voice = await self.start(delay=.05)
        long_reply = b'\x30' * 240000  # 5 s
        await self.converse([delta('r1', long_reply), 'pause',
                             dict(type='input_audio_buffer.speech_started'), 'pause'])
        await self.until(lambda: voice.proc is None and self.files())
        self.assertLess(len(self.files()[0].read_bytes()), len(long_reply))

    async def test_tool_calls_round_trip_in_chicken_mode(self):
        await self.start()
        calls = []
        async def on_tool(name, arguments):
            calls.append((name, json.loads(arguments)))
            return '已鸡鸣一声'
        fake = FakeQwen([
            dict(type='response.function_call_arguments.done', call_id='c1', name='sound', arguments='{"kind":"crow"}'),
            'pause', dict(type='response.done', response=dict(status='completed')), 'pause',
            dict(type='response.text.delta', delta='咯咯'), dict(type='response.text.done', text='咯咯！'), 'pause'])
        app = web.Application()
        app.router.add_get('/realtime', fake.handler)
        runner = web.AppRunner(app)
        await runner.setup()
        port = int(endpoint().rsplit(':', 1)[1])
        await web.TCPSite(runner, '127.0.0.1', port).start()
        (await self.link()).close()
        logs, talks = [], []
        import zmq.asyncio
        context = zmq.asyncio.Context()
        tools = [dict(type='function', function=dict(name='sound', description='', parameters=dict(type='object', properties={})))]
        try:
            await asyncio.wait_for(qwen_voice.converse(
                context, self.host_config, 'ws://127.0.0.1:%d/realtime' % port, 'k', [sys.executable, '-c', MIC],
                instructions='chicken', log=lambda kind, text: logs.append((kind, text)), started=talks.append,
                speech=False, tools=tools, on_tool=on_tool), 15)
        finally:
            context.destroy(linger=0)
            await runner.cleanup()
        self.assertEqual(fake.update['session']['modalities'], ['text'])
        self.assertEqual(fake.update['session']['tools'], tools)
        self.assertEqual(calls, [('sound', dict(kind='crow'))])
        kinds = [e['type'] for e in fake.events]
        output = next(e for e in fake.events if e['type'] == 'conversation.item.create')['item']
        self.assertEqual(output, dict(type='function_call_output', call_id='c1', output='已鸡鸣一声'))
        self.assertEqual(kinds.count('response.create'), 1)
        self.assertLess(kinds.index('conversation.item.create'), kinds.index('response.create'))
        self.assertIn(('robot', '咯咯！'), logs)
        self.assertIn(('robot_partial', '咯咯'), logs)
        self.assertTrue(any(kind == 'tool' and 'sound' in text for kind, text in logs))

    async def test_speech_can_be_switched_mid_session(self):
        sent = []
        class Ws:
            async def send_str(self, text):
                sent.append(json.loads(text))
        class Link:
            stopped = 0
            async def stop(self):
                Link.stopped += 1
        talk = qwen_voice.Conversation(Ws(), Link(), None)
        await talk.set_speech(True, 'talk')
        await talk.set_speech(False, 'cluck')
        self.assertEqual([e['session']['modalities'] for e in sent], [['text', 'audio'], ['text']])
        self.assertEqual(sent[1]['session']['instructions'], 'cluck')
        self.assertEqual(Link.stopped, 1)

    async def test_half_duplex_sends_silence_while_robot_speaks(self):
        sent = []
        class Ws:
            async def send_str(self, text):
                sent.append(base64.b64decode(json.loads(text)['audio']))
        mic = asyncio.StreamReader()
        mic.feed_data(b'\x01' * 6400)
        mic.feed_eof()
        talk = qwen_voice.Conversation(Ws(), None, mic, half_duplex=True)
        talk.speaking_until = time.monotonic() + 10
        with self.assertRaises(asyncio.IncompleteReadError):
            await talk.uplink()
        self.assertEqual(sent, [bytes(3200), bytes(3200)])

    async def test_sound_effect_mutes_mic_even_in_full_duplex(self):
        sent = []
        class Ws:
            async def send_str(self, text):
                sent.append(base64.b64decode(json.loads(text)['audio']))
        mic = asyncio.StreamReader()
        mic.feed_data(b'\x01' * 6400)
        mic.feed_eof()
        talk = qwen_voice.Conversation(Ws(), None, mic, half_duplex=False)
        talk.mute(1.5)
        with self.assertRaises(asyncio.IncompleteReadError):
            await talk.uplink()
        self.assertEqual(sent, [bytes(3200), bytes(3200)])



    async def gated(self, chunks):
        sent = []
        class Ws:
            async def send_str(self, text):
                sent.append(base64.b64decode(json.loads(text)['audio']))
        mic = asyncio.StreamReader()
        for chunk in chunks:
            mic.feed_data(chunk)
        mic.feed_eof()
        talk = qwen_voice.Conversation(Ws(), None, mic, half_duplex=False)
        talk.speaking_until = time.monotonic() + 10
        with self.assertRaises(asyncio.IncompleteReadError):
            await talk.uplink()
        return talk, sent

    async def test_full_duplex_gate_blocks_echo_while_robot_speaks(self):
        echo, loud = tone(.005), tone(.3)  # about -49 and -13 dBFS
        talk, sent = await self.gated([echo, echo, loud, echo])  # one loud chunk alone is not speech
        self.assertEqual(sent, [bytes(3200)] * 4)
        self.assertEqual(talk.gate['opened'], 0)
        self.assertLess(talk.gate['echo'], qwen_voice.GATE_DB)

    async def test_full_duplex_gate_lets_loud_voice_through(self):
        echo, loud = tone(.005), tone(.3)
        talk, sent = await self.gated([echo, loud, loud, echo])
        self.assertEqual(sent, [bytes(3200), bytes(3200), loud, loud, echo])  # held onset + rest, gate stays open
        self.assertEqual(talk.gate['opened'], 1)

    async def test_stalled_mic_is_reported(self):
        logged = []
        class Ws:
            async def send_str(self, text):
                pass
        mic = asyncio.StreamReader()
        talk = qwen_voice.Conversation(Ws(), None, mic, log=lambda kind, text: logged.append(kind))
        with mock.patch.object(qwen_voice, 'MIC_STALL', .05):
            task = asyncio.create_task(talk.uplink())
            await asyncio.sleep(.2)
            mic.feed_data(bytes(3200))
            mic.feed_eof()
            with self.assertRaises(asyncio.IncompleteReadError):
                await task
        self.assertEqual(logged, ['error', 'status'])  # reported once, then recovery

    def test_level_db(self):
        self.assertEqual(qwen_voice.level_db(bytes(3200)), -90.3)
        self.assertAlmostEqual(qwen_voice.level_db(tone(.3)), -13.5, delta=.5)

class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(dir=ROOT/'tests')
        self.path = Path(self.dir.name) / 'qwen.private.json'
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def write(self, data, mode=0o600):
        self.path.write_text(json.dumps(data))
        self.path.chmod(mode)

    def test_reads_private_file_with_default_region(self):
        self.write(dict(api_key='sk-file', workspace_id='ws-file'))
        self.assertEqual(qwen_voice.credentials(self.path),
                         dict(api_key='sk-file', workspace_id='ws-file', region='cn-beijing'))

    def test_environment_overrides_file(self):
        self.write(dict(api_key='sk-file', workspace_id='ws-file', region='cn-beijing'))
        os.environ.update(DASHSCOPE_API_KEY='sk-env', DASHSCOPE_REGION='ap-southeast-1')
        found = qwen_voice.credentials(self.path)
        self.assertEqual((found['api_key'], found['workspace_id'], found['region']), ('sk-env', 'ws-file', 'ap-southeast-1'))

    def test_refuses_group_or_world_readable_file(self):
        self.write(dict(api_key='sk-file'), mode=0o644)
        with self.assertRaisesRegex(ValueError, 'chmod 600'):
            qwen_voice.credentials(self.path)

    def test_rejects_unknown_fields_and_ignores_blank_values(self):
        self.write(dict(api_key='sk', password='x'))
        with self.assertRaisesRegex(ValueError, 'api_key'):
            qwen_voice.credentials(self.path)
        self.write(dict(api_key='  ', workspace_id='ws'))
        self.assertNotIn('api_key', qwen_voice.credentials(self.path))

    def test_missing_file_is_empty(self):
        self.assertEqual(qwen_voice.credentials(self.path), dict(region='cn-beijing'))


if __name__ == '__main__':
    unittest.main()
