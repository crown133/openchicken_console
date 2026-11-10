"""Speaker downlink over real CURVE sockets; a fake player replaces aplay."""
import asyncio
from pathlib import Path
import socket
import sys
import tempfile
import unittest

import zmq
import zmq.asyncio
from zmq.auth.asyncio import AsyncioAuthenticator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from agent.system_agent import HostKey
from agent.voice_out import VoiceOut
from agent.runtime_agent import RuntimeAgent
from host.voice_out import VoiceLink
from test_readonly import configs

# Copies stdin to the next free out-N file, optionally slowly.
RECORDER = '''
import itertools,os,sys,time
for i in itertools.count():
    try:f=open(os.path.join(sys.argv[1],"out-%d"%i),"xb");break
    except FileExistsError:pass
with f:
    while b:=sys.stdin.buffer.read(4096):
        f.write(b);f.flush();time.sleep(float(sys.argv[2]))
'''


def endpoint():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return 'tcp://127.0.0.1:' + str(s.getsockname()[1])


class VoiceFixture(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory(dir=ROOT/'tests')
        self.out = Path(self.dir.name)
        self.agent_config, self.host_config = configs(endpoint())
        audio = endpoint()
        for c in (self.agent_config, self.host_config):
            c['audio_endpoint'] = audio
        self.context = zmq.asyncio.Context()
        self.auth = AsyncioAuthenticator(self.context)
        self.auth.start()
        self.auth.configure_curve_callback('console-t1', HostKey(self.agent_config['peer_public_key']))
        self.tasks = []

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.auth.stop()
        self.context.destroy(linger=0)
        self.dir.cleanup()

    async def start(self, player=None, delay=0.):
        voice = VoiceOut(self.agent_config, player or [sys.executable, '-c', RECORDER, str(self.out), str(delay)])
        self.tasks.append(asyncio.create_task(voice.run(self.context)))
        return voice

    async def link(self, config=None):
        link = VoiceLink(self.context, config or self.host_config)
        for _ in range(100):  # IMMEDIATE: wait until the CURVE handshake completes
            if await link._send(dict(type='probe')):
                return link
            await asyncio.sleep(.02)
        return link

    async def until(self, check, timeout=5):
        async def wait():
            while not check():
                await asyncio.sleep(.02)
        await asyncio.wait_for(wait(), timeout)

    def files(self):
        return sorted(self.out.glob('out-*'))


class VoiceOutTests(VoiceFixture):
    async def test_chunks_are_played_in_order_then_device_released(self):
        voice = await self.start()
        link = await self.link()
        chunks = [bytes([i]) * 4800 for i in range(3)]
        for i, chunk in enumerate(chunks):
            self.assertTrue(await link.send('u1', chunk, final=i == 2))
        await self.until(lambda: voice.status['played_bytes'] == 14400 and voice.proc is None)
        self.assertEqual([p.read_bytes() for p in self.files()], [b''.join(chunks)])
        self.assertEqual(voice.status['state'], 'idle')
        self.assertIsNone(voice.status['error'])
        link.close()

    async def test_new_utterance_interrupts_the_old_one(self):
        voice = await self.start(delay=.05)
        link = await self.link()
        await link.send('a', b'\x01' * 400000)  # far more than the pipe holds
        await self.until(lambda: voice.status['played_bytes'] > 0)
        await link.send('b', b'\x02' * 4800, final=True)
        await self.until(lambda: voice.status['utterance'] == 'b' and voice.proc is None and len(self.files()) == 2)
        first, second = [p.read_bytes() for p in self.files()]
        self.assertLess(len(first), 400000)
        self.assertEqual(second, b'\x02' * 4800)
        link.close()

    async def test_stop_cuts_playback(self):
        voice = await self.start(delay=.05)
        link = await self.link()
        await link.send('a', b'\x01' * 400000)
        await self.until(lambda: voice.status['played_bytes'] > 0)
        await link.stop()
        await self.until(lambda: voice.proc is None)
        self.assertLess(len(self.files()[0].read_bytes()), 400000)
        self.assertIsNone(voice.status['error'])
        link.close()

    async def test_unfinished_utterance_releases_device_after_idle(self):
        voice = await self.start()
        voice.idle = .2
        link = await self.link()
        await link.send('u', b'\x00' * 4800)
        await self.until(lambda: voice.status['played_bytes'] == 4800 and voice.proc is None)
        link.close()

    async def test_player_failure_is_reported(self):
        busy = [sys.executable, '-c', 'import sys;sys.stdin.buffer.read(1);'
                'sys.stderr.write("aplay: main: audio open error: Device or resource busy\\n");sys.exit(1)']
        voice = await self.start(player=busy)
        link = await self.link()
        await link.send('u', b'\x00' * 4800, final=True)
        await self.until(lambda: voice.status['state'] == 'error')
        self.assertIn('Device or resource busy', voice.status['error'])
        link.close()

    async def test_unknown_host_key_is_refused(self):
        voice = await self.start()
        public, secret = zmq.curve_keypair()
        stranger = dict(self.host_config, public_key=public.decode(), secret_key=secret.decode())
        link = await self.link(stranger)
        await link.send('u', b'\x00' * 4800, final=True)
        await asyncio.sleep(.5)
        self.assertEqual(self.files(), [])
        self.assertEqual(voice.status['played_bytes'], 0)
        link.close()

    async def test_first_message_after_idle_link_is_delivered(self):
        # Regression: a spurious zmq.Again from recv_multipart used to end the receiver task.
        voice = await self.start()
        link = VoiceLink(self.context, self.host_config)
        await asyncio.sleep(.5)  # connected and idle, no probe
        for attempt in range(3):
            self.assertTrue(await link.send('u%d' % attempt, b'\x05' * 9600, final=True))
            await self.until(lambda: voice.status['utterance'] == 'u%d' % attempt and voice.proc is None)
            await asyncio.sleep(.3)
        self.assertFalse(self.tasks[0].done())
        self.assertEqual([p.read_bytes() for p in self.files()], [b'\x05' * 9600] * 3)
        link.close()

    async def test_missing_player_is_reported_not_fatal(self):
        voice = await self.start(player=['/nonexistent/aplay'])
        link = await self.link()
        await link.send('u', b'\x00' * 4800, final=True)
        await self.until(lambda: voice.status['state'] == 'error')
        self.assertFalse(self.tasks[0].done())
        link.close()

    async def test_send_fails_fast_without_robot(self):
        link = VoiceLink(self.context, self.host_config)  # nothing bound
        self.assertFalse(await link.send('u', b'\x00' * 4800))
        link.close()

    def test_runtime_agent_only_enables_voice_when_configured(self):
        agent_config, _ = configs(endpoint())
        self.assertIsNone(RuntimeAgent(agent_config).voice)
        agent_config['audio_endpoint'] = endpoint()
        self.assertIsNotNone(RuntimeAgent(agent_config).voice)


if __name__ == '__main__':
    unittest.main()
