"""Qwen tool calls driven through the same pad_input / pad_command path as the Xbox pad.

The model acts through the WorkspaceSession of the browser that authorised it, so every check a
person's input gets (monitor mode, selected robot, control owner, console control source, 250 ms
input lifetime, pad profile hash) applies unchanged. Actions start at
once and run in the background; a new call on a channel replaces the old one. Any real input from
a person cancels the model's actions.
"""
import asyncio
import json
import time

HEAD_MAX = 2.5       # pad_head full stick, the same range the Xbox pad gives a person
WALK_SECONDS = 3.
HOLD_SECONDS = 5.
SOUND_SECONDS = 3.
TICK = .1
SKILLS = {'sit_toggle': '坐下 / 站起（切换）', 'ground_pick': '低头啄地（地面拾取）', 'kick_left': '左脚踢',
          'kick_right': '右脚踢', 'roulade': '翻滚'}
MOTION = ('walk', 'look', 'body_pose', 'mouth', 'do_skill')
# Browser messages that are a person operating the robot. Anything else (voice_*, set_mode ...) is not.
HUMAN = frozenset(('pad_input', 'pad_command', 'pad_release', 'drive', 'head', 'pose', 'mouth', 'sound', 'action',
                   'stop', 'relax', 'estop', 'release', 'init', 'enable', 'home', 'rest', 'shutdown'))
ZERO_HEAD = dict(neck_pitch=0., head_pitch=0., head_yaw=0., head_roll=0.)
REST_POSE = dict(z=0., roll=0., pitch=0., active=False)


def _number(description, low, high):
    return dict(type='number', minimum=low, maximum=high, description=description)


def tools():
    seconds = lambda high: _number('持续秒数，最长 %g 秒，到时自动停止并回到原位' % high, .2, high)
    fn = lambda name, description, properties=None, required=(): dict(type='function', function=dict(
        name=name, description=description,
        parameters=dict(type='object', properties=properties or {}, required=list(required))))
    return [
        fn('get_status', '查看机器人当前状态：是否站起并使能、是否坐着、是否有动作在执行、电压，以及你现在被允许做什么。'),
        fn('stop', '立即停止你正在做的所有动作和声音。任何时候都可以调用。'),
        fn('sound', '发出声音。crow 是一声鸡鸣；wheee 是持续的电子鸭叫，可指定时长。', dict(
            kind=dict(type='string', enum=['crow', 'wheee'], description='crow 鸡鸣，wheee 电音'),
            seconds=seconds(SOUND_SECONDS)), ['kind']),
        fn('walk', '行走。速度为正表示前进 / 向左平移 / 向左转。建议先用 0.1~0.2 m/s 的小速度。', dict(
            vx=_number('前后速度 m/s，前进为正', -.4, .4), vy=_number('左右平移速度 m/s，向左为正', -.3, .3),
            vyaw=_number('转向角速度 rad/s，向左转为正', -1., 1.), seconds=seconds(WALK_SECONDS)), ['seconds']),
        fn('look', '转头看。数值与手柄摇杆一致，最大 ±%g（推满），1 左右是明显的动作，到时回正。' % HEAD_MAX, dict(
            head_yaw=_number('左右转头，向左为正', -HEAD_MAX, HEAD_MAX),
            head_pitch=_number('抬头低头，抬头为正', -HEAD_MAX, HEAD_MAX),
            head_roll=_number('歪头，向左歪为正', -HEAD_MAX, HEAD_MAX), seconds=seconds(HOLD_SECONDS)), ['seconds']),
        fn('body_pose', '调整身体高度和倾斜（原地，不走动），到时恢复。俯仰和侧倾的正负方向尚未实机确认，先用小角度。', dict(
            z=_number('身体高度变化 m，负值蹲低，范围 -0.025~0.01', -.025, .01),
            pitch=_number('前后俯仰 rad，±0.26', -.2618, .2618), roll=_number('左右侧倾 rad，±0.26', -.2618, .2618),
            seconds=seconds(HOLD_SECONDS)), ['seconds']),
        fn('mouth', '张嘴，开度 0（闭）~1（最大），到时闭嘴。', dict(
            open=_number('开度', 0., 1.), seconds=seconds(SOUND_SECONDS)), ['open', 'seconds']),
        fn('do_skill', '执行一个预设动作。执行期间不能行走。', dict(
            skill=dict(type='string', enum=list(SKILLS), description='；'.join('%s=%s' % kv for kv in SKILLS.items()))),
           ['skill']),
    ]


def instructions(speech, control):
    text = ['你是 OpenChicken，一只会走路的小鸡机器人，住在一个实验室里。']
    if speech:
        text.append('用中文说话，简短、活泼，每次一两句。')
    else:
        text.append('你只会鸡叫，不会说人话。回应时调用 sound 工具发出鸡鸣（crow）或电音（wheee），可以配合动作；'
                    '文字回复只写拟声词或动作描述，例如「咯咯！（点点头）」，不要写完整句子。')
    if control:
        text.append('你可以用工具控制身体（walk、look、body_pose、mouth、do_skill、sound）。动作会立即开始并在后台执行，'
                    '同类的新指令会替换旧的；不确定状态时先调用 get_status。初始化和策略使能只能由人在监控端操作，你做不了；机器人回“press Start”就是还没使能。安全第一：没有被明确要求就不要走动，速度从小开始。')
    else:
        text.append('现在没有允许你做动作：walk、look、body_pose、mouth、do_skill 会被拒绝，只能用 sound 发声。'
                    '被要求做动作时，用叫声表示做不到。')
    text.append('工具返回“拒绝”时不要反复重试，照实回应。但机器人状态和控制权随时会变：每次被要求做动作都要重新调用工具，'
                '不要拿之前的结果直接回答。')
    return ''.join(text)


def neutral(payload):
    """A pad frame with nothing pressed: what the browser sends every 100 ms while a person is idle."""
    if not isinstance(payload, dict):
        return False
    velocity, head, pose = payload.get('velocity') or {}, payload.get('head'), payload.get('pose')
    return (all(v == 0 for v in velocity.values()) and (head is None or all(v == 0 for v in head.values()))
            and (pose is None or not pose.get('active')) and not payload.get('mouth')
            and not payload.get('wheee') and not payload.get('crow'))


class Refused(ValueError):
    """The console or robot turned a command down; not a bad argument from the model."""


class Agent:
    def __init__(self, console, robot_id, session=None):
        self.console, self.robot_id, self.session = console, robot_id, session
        self.control = False      # "允许语音控制": motion tools allowed
        self.channels = {}        # name -> (value, monotonic deadline)
        self.used = set()         # channels touched this run, re-centred once at the end
        self.task = None
        self.last = None          # last action text, for the panel
        self.error = None

    # -- authorisation and state -------------------------------------------------------------
    def robot(self):
        conn = self.console.connections.get(self.robot_id)
        return conn.state if conn and conn.state else {}

    @property
    def owner(self):
        return self.session.owner if self.session else None

    def controlled(self):
        return bool(self.owner) and self.console.runtime_owners.get(self.robot_id) == self.owner

    def authorize(self, session, enabled):
        if enabled and self.console.runtime_owners.get(self.robot_id) != session.owner:
            raise ValueError('请先在本页面接管控制，再允许语音控制')
        self.session, self.control = session, bool(enabled)
        if not enabled:
            self.cancel('已关闭语音控制')

    def active(self):
        return self.task is not None and not self.task.done()

    def status(self):
        return dict(control=self.control, controlled=self.controlled(), active=self.active(),
                    last=self.last, error=self.error)

    def refusal(self, name):
        # Owner, control source, input age and pad profile are checked by the console, robot state by
        # robotd; only the panel's own switch is checked here.
        if name in MOTION and not self.control:
            return '拒绝：没有打开“允许语音控制”，现在只能发声'
        return None

    # -- the browser's input, arbitrated -----------------------------------------------------
    def human_input(self, owner, message):
        """False: swallow this message. Idle pad frames would cancel the model's own pad frames."""
        kind = message.get('type') if isinstance(message, dict) else None
        if not self.active() or kind not in HUMAN:
            return True
        if kind == 'pad_input' and owner == self.owner and neutral(message.get('payload')):
            return False
        self.cancel('人工操作接管')
        return True

    # -- execution ---------------------------------------------------------------------------
    async def send(self, kind, payload, notify):
        message = dict(type=kind, robot_id=self.robot_id, payload=payload, sent_at=time.time() * 1000)
        if notify:
            message['reply'] = False
        try:
            return await self.session.command(message)
        except ValueError as exc:
            raise Refused(str(exc)) from exc

    def profile(self):
        profile = self.robot().get('pad_profile')
        if not profile:
            raise Refused('机器人 agent 没有手柄配置')
        return dict(version=profile['version'], sha256=profile['sha256'])

    def frame(self, now):
        live = {name: value for name, (value, until) in self.channels.items() if until > now}
        frame = dict(velocity=live.get('velocity', dict(vx=0., vy=0., vyaw=0.)),
                     mouth=live.get('mouth', 0.), wheee='wheee' in live, crow=False, **self.profile())
        if 'head' in self.used:
            frame['head'] = live.get('head', ZERO_HEAD)
        if 'pose' in self.used:
            frame['pose'] = live.get('pose', REST_POSE)
        return frame

    async def loop(self):
        try:
            while any(until > time.monotonic() for _, until in self.channels.values()):
                await self.send('pad_input', self.frame(time.monotonic()), notify=True)
                await asyncio.sleep(TICK)
            self.channels.clear()
            await self.send('pad_input', self.frame(time.monotonic()), notify=True)  # back to rest, once
        except (ValueError, KeyError, asyncio.TimeoutError, OSError) as exc:
            if self.task is asyncio.current_task():
                self.error = str(exc) or type(exc).__name__
                self.channels.clear()
        finally:
            if self.task is asyncio.current_task():  # a cancelled loop must not clear a newer run
                self.used.clear()

    def start(self, channel, value, seconds):
        self.channels[channel] = (value, time.monotonic() + seconds)
        self.used.add(channel)
        if not self.active():
            self.error = None
            self.task = asyncio.create_task(self.loop())

    def cancel(self, reason):
        if self.active():
            self.task.cancel()
            self.last = reason
        self.task = None  # inactive at once; the cancelled loop exits at its next await
        self.channels.clear()
        self.used.clear()

    async def call(self, name, arguments):
        try:
            args = json.loads(arguments) if arguments else {}
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return '拒绝：参数不是 JSON 对象'
        if name == 'get_status':
            state = self.robot()
            return json.dumps(dict(
                站立=state.get('bringup'), 使能=state.get('enabled'), 坐着=state.get('seated'),
                预设动作=(state.get('action') or {}).get('status'), 电压=(state.get('system') or {}).get('voltage'),
                有人接管控制=self.controlled(), 允许做动作=self.control,
                正在执行=sorted(n for n, (_, u) in self.channels.items() if u > time.monotonic())), ensure_ascii=False)
        if name == 'stop':
            was = self.active()
            self.cancel('模型停止')
            if was:
                self.used.update(('head', 'pose'))
                try:
                    await self.send('pad_input', self.frame(time.monotonic()), notify=True)
                except Refused:
                    pass
                self.used.clear()
            return '已停止'
        refused = self.refusal(name)
        if refused:
            return refused
        clamp = lambda key, low, high, default=0.: max(low, min(high, float(args.get(key, default))))
        try:
            if name == 'sound':
                if args.get('kind') == 'crow':
                    await self.send('pad_command', dict(actions=['chirp'], **self.profile()), notify=False)
                    self.last = '鸡鸣'
                    return '已鸡鸣一声'
                if args.get('kind') != 'wheee':
                    return '拒绝：kind 只能是 crow 或 wheee'
                seconds = clamp('seconds', .2, SOUND_SECONDS, 1.)
                self.start('wheee', True, seconds)
                self.last = '电音 %.1f 秒' % seconds
            elif name == 'do_skill':
                if args.get('skill') not in SKILLS:
                    return '拒绝：未知的预设动作'
                self.cancel('执行预设动作')
                await self.send('pad_command', dict(actions=[args['skill']], **self.profile()), notify=False)
                self.last = SKILLS[args['skill']]
                return '已触发：' + self.last
            elif name == 'walk':
                seconds = clamp('seconds', .2, WALK_SECONDS, 1.)
                velocity = dict(vx=clamp('vx', -.4, .4), vy=clamp('vy', -.3, .3), vyaw=clamp('vyaw', -1., 1.))
                self.start('velocity', velocity, seconds)
                self.last = '行走 vx=%.2f vy=%.2f vyaw=%.2f，%.1f 秒' % (velocity['vx'], velocity['vy'], velocity['vyaw'], seconds)
            elif name == 'look':
                seconds = clamp('seconds', .2, HOLD_SECONDS, 1.)
                head = dict(ZERO_HEAD, **{k: clamp(k, -HEAD_MAX, HEAD_MAX) for k in ('head_yaw', 'head_pitch', 'head_roll')})
                head['head_pitch'] = -head['head_pitch']  # the robot's head_pitch is positive nose-down
                self.start('head', head, seconds)
                self.last = '转头 yaw=%.2f pitch=%.2f roll=%.2f，%.1f 秒' % (head['head_yaw'], head['head_pitch'], head['head_roll'], seconds)
            elif name == 'body_pose':
                seconds = clamp('seconds', .2, HOLD_SECONDS, 1.)
                body = self.robot()['pad_profile']['parameters']['pad_body']
                pose = dict(z=clamp('z', body['z_min'], body['z_max']), pitch=clamp('pitch', -body['pitch_max'], body['pitch_max']),
                            roll=clamp('roll', -body['roll_max'], body['roll_max']), active=True)
                self.start('pose', pose, seconds)
                self.last = '身体 z=%.3f pitch=%.2f roll=%.2f，%.1f 秒' % (pose['z'], pose['pitch'], pose['roll'], seconds)
            elif name == 'mouth':
                seconds = clamp('seconds', .2, SOUND_SECONDS, 1.)
                self.start('mouth', clamp('open', 0., 1.), seconds)
                self.last = '张嘴 %.0f%%，%.1f 秒' % (self.channels['mouth'][0] * 100, seconds)
            else:
                return '拒绝：没有这个工具'
        except Refused as exc:
            return '拒绝：机器人不接受这条指令：' + str(exc)
        except (TypeError, ValueError) as exc:
            return '拒绝：参数错误 ' + str(exc)
        return '已开始：' + self.last
