"""Talk to the robot through Qwen-Omni-Realtime: PC microphone in, robot speaker out.

    python -m host.qwen_voice --robot-config config/observers/openchicken1.host.json [--half-duplex]

Credentials come from config/qwen.private.json (git-ignored, must be chmod 600):
    {"api_key": "sk-...", "workspace_id": "ws-...", "region": "cn-beijing"}
DASHSCOPE_API_KEY / DASHSCOPE_WORKSPACE_ID / DASHSCOPE_REGION in the environment override the file.

Server VAD turns the conversation; when you start speaking, robot playback is cut (barge-in).
With the robot speaker in the same room as the PC mic, the model can hear itself and interrupt
itself: use a headset, or --half-duplex to send silence while the robot is speaking.
"""
import argparse
import array
import asyncio
import base64
import json
import math
import os
from pathlib import Path
import time

import aiohttp
import zmq.asyncio

from host.voice_out import RATE as OUT_RATE, VoiceLink

IN_RATE = 16000
CHUNK = IN_RATE * 2 // 10  # 100 ms of 16 kHz mono s16le, as the docs recommend
ECHO_TAIL = 1.  # s; network + robot playback latency, so the mic stays muted until the speaker is quiet
# Full duplex: while the robot speaks, only voice louder than its echo reaches Qwen. The headset mic is at
# the mouth and the robot speaker is across the room, so loudness tells them apart.
MIC_STALL = 2.  # s without a single mic chunk before the panel says so
GATE_DB = -32.  # dBFS RMS a 100 ms chunk must reach
GATE_CHUNKS = 2  # consecutive loud chunks (200 ms) before the gate opens, so clicks and crows don't
MODEL = 'qwen3.8-omni-flash-realtime'
INSTRUCTIONS = '你是一只名叫 OpenChicken 的小机器鸡，说话简短、活泼，用中文回答。'
MIC_COMMAND = ['arecord', '-q', '-D', 'default', '-f', 'S16_LE', '-r', str(IN_RATE), '-c', '1', '-t', 'raw']
CREDENTIALS = Path(__file__).resolve().parents[1] / 'config' / 'qwen.private.json'
HOSTS = {'cn-beijing': '{}.cn-beijing.maas.aliyuncs.com', 'ap-southeast-1': '{}.ap-southeast-1.maas.aliyuncs.com'}


def level_db(chunk):
    """RMS of s16le audio in dBFS (-90.3 for digital silence)."""
    samples = array.array('h', chunk)
    power = sum(x * x for x in samples) / max(1, len(samples))
    return round(20 * math.log10(max(math.sqrt(power), 1.) / 32768.), 1)


def session_update(voice, instructions, speech=True, tools=None):
    session = dict(
        modalities=['text', 'audio'] if speech else ['text'], instructions=instructions,
        audio=dict(input=dict(format=dict(type='pcm', sample_rate=IN_RATE, sample_format='s16le', channels=1,
                                          packing='interleaved', channel_layout='mono')),
                   output=dict(voice=voice, format=dict(type='pcm', sample_rate=OUT_RATE))),
        input_audio_transcription=dict(model='qwen3-asr-flash-realtime'),
        turn_detection=dict(type='server_vad', threshold=.5, silence_duration_ms=800))
    if tools:
        session['tools'] = tools
    return dict(type='session.update', session=session)


class Conversation:
    def __init__(self, ws, link, mic, half_duplex=False, log=lambda kind, text: print(kind + ': ' + text),
                 on_tool=None):
        self.ws, self.link, self.mic, self.half_duplex, self.log = ws, link, mic, half_duplex, log
        self.on_tool = on_tool  # async (name, arguments_json) -> result text; must return promptly
        self.followup = False
        self.speaking_until = 0.  # estimated end of robot playback
        self.muted_until = 0.  # mic muted while the robot plays a sound effect (its echo is not speech)
        self.gate = dict(threshold=GATE_DB, level=None, echo=None, opened=0)  # dBFS, shown for tuning
        self.held = []  # loud chunks waiting for the gate to open
        self.gate_open = False
        self.response = None
        self.started = 0.
        self.sent = 0
        self.dropped = 0
        self.paused = False
        self.robot_text = ''

    async def send(self, event):
        await self.ws.send_str(json.dumps(event))

    async def append(self, chunk):
        await self.send(dict(type='input_audio_buffer.append', audio=base64.b64encode(chunk).decode()))

    async def read_mic(self):
        """Next chunk; a mic that stops delivering (a stalled Bluetooth call link) is reported, not silent."""
        stalled = False
        while True:
            try:
                chunk = await asyncio.wait_for(self.mic.readexactly(CHUNK), MIC_STALL)
            except asyncio.TimeoutError:
                if not stalled:
                    stalled = True
                    self.log('error', '麦克风 %.0f 秒没有数据：蓝牙耳机的通话链路可能卡住了，重新连接耳机并切到 HFP' % MIC_STALL)
                continue
            if stalled:
                self.log('status', '麦克风恢复')
            return chunk

    async def uplink(self):
        while chunk := await self.read_mic():
            now = time.monotonic()
            speaking = now < self.speaking_until
            level = self.gate['level'] = level_db(chunk)
            if not speaking:
                self.gate_open, self.held = False, []
            if self.paused or now < self.muted_until or (self.half_duplex and speaking):
                chunk = bytes(len(chunk))  # silence keeps the session alive without being heard
            elif speaking and not self.gate_open:
                if level >= self.gate['threshold']:
                    self.held.append(chunk)
                else:
                    self.held = []
                    self.gate['echo'] = level if self.gate['echo'] is None else max(self.gate['echo'], level)
                if len(self.held) >= GATE_CHUNKS:  # the user is talking over the robot: let it through
                    self.gate_open, self.gate['opened'] = True, self.gate['opened'] + 1
                    for held in self.held[:-1]:
                        await self.append(held)
                    self.held = []
                else:
                    chunk = bytes(len(chunk))
            await self.append(chunk)

    def mute(self, seconds):
        """Send silence for `seconds` plus the speaker's echo tail, e.g. while the robot crows."""
        self.muted_until = max(self.muted_until, time.monotonic() + seconds + ECHO_TAIL)

    async def set_speech(self, speech, instructions):
        """Switch spoken replies on or off mid-session; instructions are replaced, not appended."""
        await self.send(dict(type='session.update', session=dict(
            modalities=['text', 'audio'] if speech else ['text'], instructions=instructions)))
        if not speech:
            self.speaking_until = 0.
            await self.link.stop()

    async def on_function_call(self, event):
        try:
            output = await self.on_tool(event.get('name', ''), event.get('arguments') or '{}') if self.on_tool \
                else '此会话没有可用工具'
        except Exception as exc:  # the model hears the refusal instead of the session ending
            output = '执行失败：' + (str(exc) or type(exc).__name__)
        self.log('tool', '%s(%s) → %s' % (event.get('name'), event.get('arguments') or '', output))
        await self.send(dict(type='conversation.item.create', item=dict(
            type='function_call_output', call_id=event.get('call_id'), output=output)))
        self.followup = True

    async def pause(self, paused):
        """Paused: the mic sends silence and the robot stays quiet; the session stays open."""
        self.paused = bool(paused)
        if self.paused:
            self.speaking_until = 0.
            await self.link.stop()

    async def on_audio(self, event):
        if self.paused:
            return
        if event.get('response_id') != self.response:
            self.response, self.started, self.sent = event.get('response_id'), time.monotonic(), 0
        pcm = base64.b64decode(event['delta'])
        if await self.link.send(self.response, pcm):
            self.sent += len(pcm)
        else:
            self.dropped += len(pcm)
        # Playback starts roughly when audio first arrives and runs in real time from there.
        self.speaking_until = max(time.monotonic(), self.started + self.sent / (2 * OUT_RATE)) + ECHO_TAIL

    async def downlink(self):
        async for message in self.ws:
            if message.type != aiohttp.WSMsgType.TEXT:
                if message.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSE):
                    break
                continue
            event = json.loads(message.data)
            kind = event.get('type')
            if kind == 'response.audio.delta':
                await self.on_audio(event)
            elif kind == 'response.audio.done':
                await self.link.send(event.get('response_id') or self.response or '', b'', final=True)
            elif kind == 'input_audio_buffer.speech_started':
                if time.monotonic() < self.speaking_until:
                    await self.link.stop()  # barge-in: the service has already stopped generating
                    self.speaking_until = 0.
                self.log('status', '听到你在说话')
            elif kind == 'conversation.item.input_audio_transcription.delta':
                self.log('you_partial', event.get('text', '') + event.get('stash', ''))
            elif kind == 'conversation.item.input_audio_transcription.completed':
                self.log('you', event.get('transcript', ''))
            elif kind == 'response.audio_transcript.delta':
                self.robot_text += event.get('delta', '')
                self.log('robot_partial', self.robot_text)
            elif kind == 'response.audio_transcript.done':
                self.robot_text = ''
                self.log('robot', event.get('transcript', ''))
            elif kind == 'response.text.delta':
                self.robot_text += event.get('delta', '')
                self.log('robot_partial', self.robot_text)
            elif kind == 'response.text.done':
                self.robot_text = ''
                self.log('robot', event.get('text', ''))
            elif kind == 'response.function_call_arguments.done':
                await self.on_function_call(event)
            elif kind == 'response.done' and self.followup:
                self.followup = False  # one follow-up after every tool result of this response
                await self.send(dict(type='response.create'))
            elif kind == 'error':
                self.log('error', json.dumps(event.get('error'), ensure_ascii=False))
        return 'closed'


async def connect(session, url, key, voice, instructions, speech=True, tools=None):
    ws = await session.ws_connect(url, headers={'Authorization': 'Bearer ' + key}, heartbeat=20)
    async def expect(kind):
        while True:
            message = await asyncio.wait_for(ws.receive(), 10)
            if message.type != aiohttp.WSMsgType.TEXT:
                raise ConnectionError('websocket closed during setup: %s %s' % (message.type, message.extra))
            event = json.loads(message.data)
            if event.get('type') == 'error':
                raise ConnectionError(json.dumps(event.get('error'), ensure_ascii=False))
            if event.get('type') == kind:
                return event
    await expect('session.created')
    await ws.send_str(json.dumps(session_update(voice, instructions, speech, tools)))
    await expect('session.updated')
    return ws


def credentials(path=None):
    """api_key / workspace_id / region from the private file, overridden by the environment."""
    path = Path(path or CREDENTIALS)
    found = {}
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise ValueError('%s 权限过宽，请执行 chmod 600 %s' % (path.name, path))
        found = json.loads(path.read_text())
        if not isinstance(found, dict) or set(found) - {'api_key', 'workspace_id', 'region'}:
            raise ValueError('%s 只能包含 api_key、workspace_id、region' % path.name)
    for key, env in (('api_key', 'DASHSCOPE_API_KEY'), ('workspace_id', 'DASHSCOPE_WORKSPACE_ID'),
                     ('region', 'DASHSCOPE_REGION')):
        if os.environ.get(env):
            found[key] = os.environ[env]
    found = {k: v for k, v in found.items() if isinstance(v, str) and v.strip()}
    found.setdefault('region', 'cn-beijing')
    return found


def realtime_url(workspace, region='cn-beijing', model=MODEL):
    if not workspace:
        raise ValueError('需要百炼工作空间 ID（config/qwen.private.json 的 workspace_id）')
    if region not in HOSTS:
        raise ValueError('unknown region ' + region)
    return 'wss://%s/api-ws/v1/realtime?model=%s' % (HOSTS[region].format(workspace), model)


async def converse(context, config, url, key, mic_command, voice='Tina', instructions='', half_duplex=False,
                   log=lambda kind, text: print(kind + ': ' + text), started=None, speech=True, tools=None,
                   on_tool=None):
    """One conversation until the socket closes, the mic ends or the task is cancelled."""
    if not config.get('audio_endpoint'):
        raise ValueError('robot config has no audio_endpoint')
    link = VoiceLink(context, config)
    mic = await asyncio.create_subprocess_exec(*mic_command, stdout=asyncio.subprocess.PIPE)
    try:
        async with aiohttp.ClientSession() as session:
            ws = await connect(session, url, key, voice, instructions, speech, tools)
            talk = Conversation(ws, link, mic.stdout, half_duplex, log, on_tool)
            if started:
                started(talk)
            jobs = [asyncio.create_task(talk.uplink()), asyncio.create_task(talk.downlink())]
            try:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    if job.exception() and not isinstance(job.exception(), asyncio.IncompleteReadError):
                        raise job.exception()
            finally:
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)
                await link.stop()
                await ws.close()
            if talk.dropped:
                log('error', '%d 字节语音未送达机器人' % talk.dropped)
    finally:
        if mic.returncode is None:
            mic.terminate()
        await mic.wait()
        link.close()


async def run(args, log=lambda kind, text: print(text if kind == 'status' else kind + ': ' + text)):
    try:
        found = credentials(args.credentials)
        if not found.get('api_key'):
            raise ValueError('缺少 api_key：写入 %s 或设置 DASHSCOPE_API_KEY' % (args.credentials or CREDENTIALS))
        key = found['api_key']
        url = args.url or realtime_url(args.workspace or found.get('workspace_id'),
                                       args.region or found['region'], args.model)
    except ValueError as exc:
        raise SystemExit(str(exc))
    config = json.loads(args.robot_config.read_text())
    context = zmq.asyncio.Context()
    try:
        await converse(context, config, url, key, args.mic_command, args.voice, args.instructions, args.half_duplex,
                       log, started=lambda talk: log('status', 'connected to %s; speak now (Ctrl+C to quit)' % args.model))
    finally:
        context.destroy(linger=0)


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--robot-config', type=Path, required=True)
    p.add_argument('--credentials', type=Path, help='default: config/qwen.private.json')
    p.add_argument('--workspace', help='override workspace_id from the credentials file')
    p.add_argument('--region', choices=sorted(HOSTS), help='override region from the credentials file')
    p.add_argument('--model', default=MODEL)
    p.add_argument('--voice', default='Tina')
    p.add_argument('--instructions', default=INSTRUCTIONS)
    p.add_argument('--half-duplex', action='store_true', help='send silence while the robot is speaking')
    p.add_argument('--url', help=argparse.SUPPRESS)  # tests
    p.add_argument('--mic-command', nargs='+', default=MIC_COMMAND, help=argparse.SUPPRESS)
    return p


if __name__ == '__main__':
    try:
        asyncio.run(run(parser().parse_args()))
    except KeyboardInterrupt:
        pass
