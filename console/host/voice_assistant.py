"""Qwen voice conversation owned by the console host: PC microphone in, robot speaker out.

One conversation at a time (one microphone). Credentials come from config/qwen.private.json on the
host; nothing secret reaches the browser or the frame. Spoken replies are off by default: the robot is
a chicken and only crows unless "语音对话" is switched on. Motion tools need "允许语音控制".
"""
import asyncio
from collections import deque
import time

from host import qwen_voice, voice_agent

# Built-in Qwen3.8 realtime voices (Model Studio voice list). No cloned real-person voices.
VOICES = ('Tina', 'Cindy', 'Momo', 'Kiki', 'Cici', 'Mia', 'Ryan', 'Evan', 'Dylan', 'Rocky')

STATES = ('idle', 'connecting', 'listening', 'speaking', 'error')


class VoiceAssistant:
    def __init__(self, console, mic_command=None, url=None, credentials=None):
        self.console = console
        self.mic_command = mic_command or qwen_voice.MIC_COMMAND
        self.url = url  # tests only
        self.credentials = credentials  # path; default config/qwen.private.json
        self.task = None
        self.talk = None
        self.robot_id = None
        self.half_duplex = False
        self.state = 'idle'
        self.error = None
        self.transcript = deque(maxlen=40)
        self.partial = dict(you='', robot='')  # text still being spoken, shown live
        self.paused = False
        self.speech = False
        self.voice = VOICES[0]
        self.agent = None
        self.told = ''

    def robot_config(self, robot_id):
        config = self.console.readonly
        if not config or config.get('robot_id') != robot_id or not config.get('audio_endpoint'):
            return None
        return config

    def missing(self):
        try:
            found = qwen_voice.credentials(self.credentials)
        except ValueError as exc:
            return [str(exc)]
        missing = [] if found.get('api_key') else ['api_key']
        if not self.url and not found.get('workspace_id'):
            missing.append('workspace_id')
        return missing

    def status(self):
        state = self.state
        if state == 'listening' and self.paused:
            state = 'paused'
        elif state == 'listening' and self.talk and time.monotonic() < self.talk.speaking_until:
            state = 'speaking'
        robot = self.console.readonly
        return dict(state=state, robot_id=self.robot_id, half_duplex=self.half_duplex, error=self.error,
                    missing=self.missing(), model=qwen_voice.MODEL,
                    robots=[robot['robot_id']] if robot and robot.get('audio_endpoint') else [],
                    paused=self.paused, partial=dict(self.partial), transcript=list(self.transcript),
                    speech=self.speech, voice=self.voice, voices=list(VOICES),
                    agent=self.agent.status() if self.agent else None,
                    gate=dict(self.talk.gate) if self.talk else None)

    def log(self, kind, text):
        if kind == 'status':
            return
        if kind in ('you_partial', 'robot_partial'):
            self.partial[kind[:-8]] = text
            return
        if kind in self.partial:
            self.partial[kind] = ''
        self.transcript.append(dict(time=time.time(), role=kind, text=text))
        if kind == 'error':
            self.console.event(self.robot_id, '语音对话：' + text)

    def human_input(self, owner, message):
        return self.agent.human_input(owner, message) if self.agent else True

    def instructions(self):
        self.told = self.agent.summary() if self.agent else ''
        return voice_agent.instructions(self.speech, bool(self.agent and self.agent.control), self.told)

    async def retune(self):
        if self.talk:
            await self.talk.set_speech(self.speech, self.instructions())

    async def watch(self):
        """Tell the model when the robot's situation changes (stood up, sat, lost control ...)."""
        while True:
            await asyncio.sleep(.5)
            if self.talk and self.agent and self.agent.summary() != self.told:
                await self.retune()

    async def set_speech(self, enabled):
        self.speech = bool(enabled)
        await self.retune()
        self.console.event(self.robot_id, '语音对话：' + ('开口说话' if self.speech else '只会鸡叫'))
        return self.status()

    async def set_control(self, session, enabled):
        if not self.agent:
            raise ValueError('请先开始对话')
        self.agent.authorize(session, enabled)
        await self.retune()
        self.console.event(self.robot_id, '语音控制已' + ('允许' if enabled else '关闭'))
        return self.status()

    async def start(self, robot_id, half_duplex=False, session=None, speech=None, voice=None):
        if self.task and not self.task.done():
            raise ValueError('语音对话已在进行')
        config = self.robot_config(robot_id)
        if not config:
            raise ValueError('所选机器人没有配置语音下行（audio_endpoint）')
        if self.missing():
            raise ValueError('Qwen 配置不完整：' + '、'.join(self.missing()))
        found = qwen_voice.credentials(self.credentials)
        url = self.url or qwen_voice.realtime_url(found['workspace_id'], found['region'])
        self.robot_id, self.half_duplex, self.error, self.talk = robot_id, bool(half_duplex), None, None
        self.paused, self.partial = False, dict(you='', robot='')
        if speech is not None:
            self.speech = bool(speech)
        if voice is not None:
            if voice not in VOICES:
                raise ValueError('未知音色：%s' % voice)
            self.voice = voice
        self.agent = voice_agent.Agent(self.console, robot_id, session)
        self.state = 'connecting'
        self.task = asyncio.create_task(self.run(config, url, found['api_key']))
        self.console.event(robot_id, '语音对话开始')
        return self.status()

    async def on_tool(self, name, arguments):
        output = await self.agent.call(name, arguments)
        remaining = self.agent.sound_until - time.monotonic()
        if self.talk and remaining > 0:  # the mic must not hear the robot crow
            self.talk.mute(remaining)
        return output

    async def run(self, config, url, key):
        def started(talk):
            self.talk, self.state = talk, 'listening'
        watcher = asyncio.create_task(self.watch())
        try:
            await qwen_voice.converse(self.console.context, config, url, key, self.mic_command,
                                      voice=self.voice, instructions=self.instructions(),
                                      half_duplex=self.half_duplex, log=self.log, started=started,
                                      speech=self.speech, tools=voice_agent.tools(), on_tool=self.on_tool)
            self.state = 'idle'
            self.console.event(self.robot_id, '语音对话已结束')
        except asyncio.CancelledError:
            self.state = 'idle'
            raise
        except Exception as exc:  # shown in the panel; the console keeps running
            self.state, self.error = 'error', str(exc) or type(exc).__name__
            self.console.event(self.robot_id, '语音对话出错：' + self.error)
        finally:
            watcher.cancel()
            self.talk = None
            if self.agent:
                self.agent.cancel('对话结束')

    async def pause(self, paused):
        if not self.talk:
            raise ValueError('语音对话尚未连接')
        await self.talk.pause(paused)
        self.paused = bool(paused)
        if self.paused and self.agent:
            self.agent.cancel('对话暂停')
        if self.paused:
            self.partial['robot'] = ''
        self.console.event(self.robot_id, '语音对话已暂停' if self.paused else '语音对话继续')
        return self.status()

    async def stop(self):
        if self.agent:
            self.agent.cancel('对话停止')
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.wait({self.task}, timeout=1)
            self.console.event(self.robot_id, '语音对话已停止')
        self.state, self.error, self.paused = 'idle', None, False
        self.partial = dict(you='', robot='')
        return self.status()
