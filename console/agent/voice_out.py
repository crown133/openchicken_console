"""Robot speaker downlink: 24 kHz mono S16LE PCM from the host, played with aplay.

Separate PULL socket so speech never queues behind control requests. Same CURVE identity and
ZAP domain as the publisher: only the configured host key is accepted.
"""
import asyncio
from collections import deque
import json
import time

import zmq

RATE = 24000
MAX_BUFFER = RATE * 2 * 30  # 30 s of audio held on the robot at most


class VoiceOut:
    idle = 1.0  # close the device when a non-final utterance stops arriving

    def __init__(self, config, player=None):
        self.config = config
        device = config.get('audio_device', 'plughw:aic3104')
        self.player = player or ['aplay', '-q', '-D', device, '-t', 'raw', '-f', 'S16_LE',
                                 '-r', str(RATE), '-c', '1']
        self.queue = deque()
        self.queued = 0
        self.final = False
        self.utterance = None
        self.last_chunk = 0.
        self.proc = None
        self.wake = asyncio.Event()
        self.status = dict(state='idle', utterance=None, played_bytes=0, dropped_bytes=0, error=None)

    def cancel(self):
        self.queue.clear()
        self.queued = 0
        self.final = False
        if self.proc and self.proc.returncode is None:
            self.proc.kill()

    def receive(self, header, pcm):
        if header.get('robot_id') != self.config['robot_id']:
            return
        if header.get('type') == 'stop':
            self.cancel()
            self.utterance = None
        elif header.get('type') == 'chunk' and isinstance(header.get('utterance'), str):
            if header['utterance'] != self.utterance:
                self.cancel()  # a new utterance interrupts the old one
                self.utterance = header['utterance']
                self.status.update(utterance=self.utterance, played_bytes=0, dropped_bytes=0, error=None)
            pcm = pcm[:len(pcm) - len(pcm) % 2]
            if self.queued + len(pcm) > MAX_BUFFER:
                self.status['dropped_bytes'] += len(pcm)
            elif pcm:
                self.queue.append(pcm)
                self.queued += len(pcm)
            self.final = bool(header.get('final'))
            self.last_chunk = time.monotonic()
        self.wake.set()

    async def finish(self, proc):
        if proc.stdin and not proc.stdin.is_closing():
            proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 30)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        error = (await proc.stderr.read()).decode(errors='replace').strip()
        if proc.returncode not in (0, -9):  # -9 is our own interruption
            self.status['error'] = error.splitlines()[-1] if error else 'player exit %s' % proc.returncode
        if self.proc is proc:
            self.proc = None
        self.status['state'] = 'error' if self.status['error'] else 'idle'

    async def writer(self):
        while True:
            try:
                await asyncio.wait_for(self.wake.wait(), .2)
            except asyncio.TimeoutError:
                pass
            self.wake.clear()
            if self.queue and self.proc is None:
                try:
                    self.proc = await asyncio.create_subprocess_exec(
                        *self.player, stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
                except OSError as exc:  # a missing player must not take the agent down
                    self.cancel()
                    self.status.update(state='error', error=str(exc))
                    continue
                self.status.update(state='playing', error=None)
            proc = self.proc
            if proc is None:
                continue
            try:
                while self.queue and proc.returncode is None:
                    data = self.queue.popleft()
                    self.queued -= len(data)
                    proc.stdin.write(data)
                    await proc.stdin.drain()
                    self.status['played_bytes'] += len(data)
            except (BrokenPipeError, ConnectionResetError):
                self.cancel()
                await self.finish(proc)
                continue
            if proc.returncode is not None or (not self.queue and (
                    self.final or time.monotonic() - self.last_chunk > self.idle)):
                await self.finish(proc)

    async def run(self, context):
        socket = context.socket(zmq.PULL)
        socket.setsockopt(zmq.LINGER, 0)
        socket.setsockopt(zmq.RCVHWM, 256)
        socket.setsockopt(zmq.ZAP_DOMAIN, b'console-t1')
        socket.curve_publickey = self.config['public_key'].encode()
        socket.curve_secretkey = self.config['secret_key'].encode()
        socket.curve_server = True
        socket.bind(self.config['audio_endpoint'])
        writer = asyncio.create_task(self.writer())
        try:
            while True:
                try:
                    frames = await socket.recv_multipart()
                except zmq.Again:  # spurious wake-up; an escaping error would stop the whole agent
                    continue
                if writer.done():
                    writer.result()
                try:
                    header = json.loads(frames[0])
                except (ValueError, IndexError):
                    continue
                if isinstance(header, dict):
                    self.receive(header, frames[1] if len(frames) > 1 else b'')
        finally:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
            self.cancel()
            if self.proc:
                await self.proc.wait()
            socket.close()
