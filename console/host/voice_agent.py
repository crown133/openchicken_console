"""Qwen tool calls driven through the same pad_input / pad_command path as the Xbox pad.

The model acts through the WorkspaceSession of the browser that authorised it, so the console's
own checks apply unchanged. Every motion tool becomes a short timeline of steps (walk / head /
body / mouth / sound / skill at once) that runs in the background; a new motion call replaces the
running one, a sound is layered on top. Named behaviours (nod, dance, turn ...) are timelines
written here, so rhythm and amplitude come from code and the model only chooses. Any real input
from a person cancels the model's actions.
"""
import asyncio
import json
import time

TICK = .1
HEAD_MAX = 2.5        # pad_head full stick, the same range the Xbox pad gives a person
SOUND_SECONDS = 3.
STEP_SECONDS = 5.
PLAN_SECONDS = 20.    # longest timeline one call may start
MAX_STEPS = 16
TURN_RATE = .8        # rad/s used by turn(); the real turn depends on the floor
SKILLS = {'sit_toggle': '坐下 / 站起（切换）', 'ground_pick': '低头啄地', 'kick_left': '左脚踢',
          'kick_right': '右脚踢', 'roulade': '翻滚'}
SKILL_SECONDS = 3.    # how long a skill step waits before the next step
FREE = ('get_status', 'stop', 'sound')  # everything else needs "允许语音控制"
# Browser messages that are a person operating the robot. Anything else (voice_*, set_mode ...) is not.
HUMAN = frozenset(('pad_input', 'pad_command', 'pad_release', 'drive', 'head', 'pose', 'mouth', 'sound', 'action',
                   'stop', 'relax', 'estop', 'release', 'init', 'enable', 'home', 'rest', 'shutdown'))
ZERO_HEAD = dict(neck_pitch=0., head_pitch=0., head_yaw=0., head_roll=0.)
REST_POSE = dict(z=0., roll=0., pitch=0., active=False)
ZERO_WALK = dict(vx=0., vy=0., vyaw=0.)
LOOK = {'left': dict(yaw=1.8), 'right': dict(yaw=-1.8), 'up': dict(pitch=1.2), 'down': dict(pitch=-1.2),
        'up_left': dict(yaw=1.4, pitch=1.), 'up_right': dict(yaw=-1.4, pitch=1.), 'center': {}}
WALK = {'forward': ('vx', 1.), 'backward': ('vx', -1.), 'left': ('vy', 1.), 'right': ('vy', -1.)}
SPEED = {'slow': .12, 'normal': .22, 'fast': .32}


def _number(description, low, high):
    return dict(type='number', minimum=low, maximum=high, description=description)


def _enum(description, values):
    return dict(type='string', enum=list(values), description=description)


def _fn(name, description, properties=None, required=()):
    return dict(type='function', function=dict(name=name, description=description, parameters=dict(
        type='object', properties=properties or {}, required=list(required))))


STEP_SCHEMA = dict(type='object', description='同时进行的动作，持续 seconds 秒；没写的部分保持原位', properties=dict(
    seconds=_number('这一步持续多久', .1, STEP_SECONDS),
    walk=dict(type='object', description='行走速度', properties=dict(
        vx=_number('前后 m/s，前进为正', -.4, .4), vy=_number('左右平移 m/s，向左为正', -.3, .3),
        vyaw=_number('转向 rad/s，向左转为正', -1., 1.))),
    head=dict(type='object', description='头的姿态，与手柄摇杆同量程，1 左右是明显的动作', properties=dict(
        yaw=_number('向左转为正', -HEAD_MAX, HEAD_MAX), pitch=_number('抬头为正', -HEAD_MAX, HEAD_MAX),
        roll=_number('向左歪为正', -HEAD_MAX, HEAD_MAX))),
    body=dict(type='object', description='原地调整身体', properties=dict(
        z=_number('高度变化 m，负值蹲低', -.025, .01), pitch=_number('前后俯仰 rad', -.26, .26),
        roll=_number('左右侧倾 rad', -.26, .26))),
    mouth=_number('张嘴开度，0 闭 1 最大', 0., 1.),
    sound=_enum('crow 在这一步开始时鸡鸣一声；wheee 这一步全程电音', ('crow', 'wheee')),
    skill=_enum('在这一步开始时执行预设动作（%s）' % '，'.join('%s=%s' % kv for kv in SKILLS.items()), SKILLS)),
    required=['seconds'])


def tools():
    times = lambda default: _number('次数，默认 %d' % default, 1, 6)
    return [
        _fn('get_status', '查看机器人当前状态：是否站起并使能、是否坐着、有没有动作在执行，以及你现在被允许做什么。'),
        _fn('stop', '立即停止你正在做的所有动作和声音，回到原位。任何时候都可以调用。'),
        _fn('sound', '发声，不打断正在做的动作。crow 鸡鸣一声；wheee 电子鸭叫，可指定时长。', dict(
            kind=_enum('crow 鸡鸣，wheee 电音', ('crow', 'wheee')),
            seconds=_number('wheee 的时长', .2, SOUND_SECONDS)), ['kind']),
        _fn('nod', '点头（同意、开心、打招呼）。', dict(times=times(2))),
        _fn('shake_head', '摇头（不同意、不知道）。', dict(times=times(2))),
        _fn('look', '朝某个方向看，停留后回正。', dict(
            direction=_enum('方向', LOOK), seconds=_number('停留秒数，默认 2', .5, STEP_SECONDS)), ['direction']),
        _fn('tilt_head', '歪头（好奇、疑惑）。', dict(direction=_enum('方向', ('left', 'right')),
                                                   seconds=_number('停留秒数，默认 1.5', .5, STEP_SECONDS)), ['direction']),
        _fn('walk', '朝一个方向走一段时间后停下。机器人需要站起并使能。', dict(
            direction=_enum('方向', WALK), seconds=_number('走多久，默认 2', .5, STEP_SECONDS),
            speed=_enum('速度，默认 normal', SPEED)), ['direction']),
        _fn('turn', '原地转身，向左为正的角度，例如 90 左转、-90 右转、180 转身。角度是估计值。', dict(
            degrees=_number('角度，向左为正', -360, 360)), ['degrees']),
        _fn('dance', '原地跳舞：扭身子、摇头、电音、张嘴。', dict(seconds=_number('时长，默认 6', 2, 12))),
        _fn('happy', '开心：鸡鸣、点头、张嘴。'),
        _fn('greet', '打招呼：抬头看、鸡鸣、点头。'),
        _fn('do_skill', '执行一个预设动作。', dict(skill=_enum('；'.join('%s=%s' % kv for kv in SKILLS.items()), SKILLS)),
            ['skill']),
        _fn('perform', '按顺序执行一串动作，用来编排上面没有的组合，例如“抬头叫一声，再左转，再点两下头”。'
                       '每一步里的各项同时进行。总时长不超过 %g 秒。' % PLAN_SECONDS, dict(
            steps=dict(type='array', items=STEP_SCHEMA, minItems=1, maxItems=MAX_STEPS),
            repeat=_number('整串重复几次，默认 1', 1, 5)), ['steps']),
    ]


def instructions(speech, control, state=''):
    text = ['你是 OpenChicken，一只会走路的小鸡机器人，住在一个实验室里。']
    if speech:
        text.append('用中文说话，简短、活泼，每次一两句。')
    else:
        text.append('你只会鸡叫，不会说人话。回应时调用 sound 工具发出鸡鸣（crow）或电音（wheee），可以配合动作；'
                    '文字回复只写拟声词或动作描述，例如「咯咯！（点点头）」，不要写完整句子。')
    if control:
        text.append('你可以用工具控制身体，优先用现成的动作（nod、shake_head、look、tilt_head、walk、turn、dance、happy、'
                    'greet、do_skill），组合动作用 perform 一次编排好，不要一步一步分开调用。动作立即开始并在后台执行，'
                    '新的动作会替换正在做的动作，sound 不会打断动作。说话时可以配合动作，比如答应时点头、疑惑时歪头。'
                    '没有被明确要求就不要走动。初始化和策略使能只能由人在监控端操作，你做不了；'
                    '机器人回“press Start”就是还没使能。')
    else:
        text.append('现在没有允许你做动作，只能用 sound 发声。被要求做动作时，用叫声表示做不到。')
    text.append('工具返回“拒绝”时不要反复重试，照实回应。机器人状态随时会变：以下面的当前状态和工具结果为准，'
                '不要拿之前的结果直接回答。')
    if state:
        text.append('当前状态：' + state)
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


def _clamp(value, low, high):
    return max(low, min(high, float(value)))


def _step(raw):
    """A model-facing step → the robot's units, clamped. Raises ValueError on a malformed step."""
    if not isinstance(raw, dict):
        raise ValueError('每一步必须是对象')
    step = dict(seconds=_clamp(raw.get('seconds', 1.), .1, STEP_SECONDS))
    if raw.get('walk') is not None:
        w = raw['walk']
        step['walk'] = dict(vx=_clamp(w.get('vx', 0), -.4, .4), vy=_clamp(w.get('vy', 0), -.3, .3),
                            vyaw=_clamp(w.get('vyaw', 0), -1., 1.))
    if raw.get('head') is not None:
        h = raw['head']
        step['head'] = dict(ZERO_HEAD, head_yaw=_clamp(h.get('yaw', 0), -HEAD_MAX, HEAD_MAX),
                            head_pitch=-_clamp(h.get('pitch', 0), -HEAD_MAX, HEAD_MAX),  # robot: + is nose-down
                            head_roll=_clamp(h.get('roll', 0), -HEAD_MAX, HEAD_MAX))
    if raw.get('body') is not None:
        b = raw['body']
        step['body'] = dict(z=_clamp(b.get('z', 0), -.025, .01), pitch=_clamp(b.get('pitch', 0), -.26, .26),
                            roll=_clamp(b.get('roll', 0), -.26, .26), active=True)
    if raw.get('mouth') is not None:
        step['mouth'] = _clamp(raw['mouth'], 0., 1.)
    if raw.get('sound') is not None:
        if raw['sound'] not in ('crow', 'wheee'):
            raise ValueError('sound 只能是 crow 或 wheee')
        step['sound'] = raw['sound']
    if raw.get('skill') is not None:
        if raw['skill'] not in SKILLS:
            raise ValueError('未知的预设动作 %s' % raw['skill'])
        step['skill'] = raw['skill']
        step['seconds'] = max(step['seconds'], SKILL_SECONDS)
    return step


def behaviour(name, args):
    """Named behaviours as model-facing steps, plus a description for the reply."""
    times = int(_clamp(args.get('times', 2), 1, 6))
    if name == 'nod':
        return [dict(seconds=.3, head=dict(pitch=-1.2)), dict(seconds=.3, head=dict(pitch=.4))] * times, '点头 %d 次' % times
    if name == 'shake_head':
        return [dict(seconds=.3, head=dict(yaw=1.5)), dict(seconds=.3, head=dict(yaw=-1.5))] * times, '摇头 %d 次' % times
    if name == 'look':
        direction = args.get('direction')
        if direction not in LOOK:
            raise ValueError('未知方向 %s' % direction)
        return [dict(seconds=_clamp(args.get('seconds', 2), .5, STEP_SECONDS), head=LOOK[direction])], '看向 ' + direction
    if name == 'tilt_head':
        roll = {'left': 1.2, 'right': -1.2}.get(args.get('direction'))
        if roll is None:
            raise ValueError('方向只能是 left 或 right')
        return [dict(seconds=_clamp(args.get('seconds', 1.5), .5, STEP_SECONDS), head=dict(roll=roll, pitch=.3))], '歪头'
    if name == 'walk':
        if args.get('direction') not in WALK:
            raise ValueError('未知方向 %s' % args.get('direction'))
        axis, sign = WALK[args['direction']]
        speed = SPEED.get(args.get('speed') or 'normal', SPEED['normal'])
        seconds = _clamp(args.get('seconds', 2), .5, STEP_SECONDS)
        return [dict(seconds=seconds, walk={axis: sign * speed})], '向 %s 走 %.1f 秒' % (args['direction'], seconds)
    if name == 'turn':
        degrees = _clamp(args.get('degrees', 0), -360, 360)
        seconds, steps = abs(degrees) / 57.2958 / TURN_RATE, []
        while seconds > 1e-3:  # a full turn is longer than one step may be
            steps.append(dict(seconds=min(seconds, STEP_SECONDS), walk=dict(vyaw=TURN_RATE if degrees > 0 else -TURN_RATE)))
            seconds -= steps[-1]['seconds']
        return steps, '转身 %+.0f°' % degrees
    if name == 'dance':
        beats = max(2, int(_clamp(args.get('seconds', 6), 2, 12) / .5))
        return [dict(seconds=.5, body=dict(roll=.18 if i % 2 else -.18), head=dict(yaw=-1.2 if i % 2 else 1.2, pitch=.4),
                     mouth=.8 if i % 2 else 0., sound='wheee' if i % 4 < 2 else None) for i in range(beats)], \
            '跳舞 %.0f 秒' % (beats * .5)
    if name == 'happy':
        return [dict(seconds=.6, head=dict(pitch=.8), mouth=1., sound='crow')] + \
            [dict(seconds=.3, head=dict(pitch=-1.)), dict(seconds=.3, head=dict(pitch=.4), mouth=.6)] * 2, '开心'
    if name == 'greet':
        return [dict(seconds=.8, head=dict(pitch=.9), mouth=.7, sound='crow'), dict(seconds=.35, head=dict(pitch=-1.)),
                dict(seconds=.35, head=dict(pitch=.3))], '打招呼'
    if name == 'do_skill':
        if args.get('skill') not in SKILLS:
            raise ValueError('未知的预设动作')
        return [dict(seconds=SKILL_SECONDS, skill=args['skill'])], SKILLS[args['skill']]
    if name == 'perform':
        steps = args.get('steps')
        if not isinstance(steps, list) or not steps:
            raise ValueError('steps 必须是非空数组')
        steps = steps[:MAX_STEPS] * int(_clamp(args.get('repeat', 1), 1, 5))
        return steps, '编排 %d 步' % len(steps)
    return None, None


class Agent:
    def __init__(self, console, robot_id, session=None):
        self.console, self.robot_id, self.session = console, robot_id, session
        self.control = False      # "允许语音控制": motion tools allowed
        self.plan = []            # steps being run, robot units
        self.task = None
        self.wheee_until = 0.     # wheee layered over (or without) a plan
        self.sound_until = 0.     # when the robot's own sounds end, so the mic can stay muted until then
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

    def summary(self):
        """The robot's situation in one line; the model is told whenever it changes."""
        state = self.robot()
        if not state or state.get('online') is False:
            body = '机器人离线'
        elif state.get('bringup') == 'Ready' and state.get('enabled'):
            body = '机器人坐着' if state.get('seated') else '机器人已站起并使能，可以走动'
        else:
            body = '机器人策略未使能（%s），不能走动和做预设动作，需要人先初始化再使能' % state.get('bringup')
        return '%s；%s；%s。' % (body, '本页面持有控制权' if self.controlled() else '没有人接管控制，什么都做不了',
                                '允许你做动作' if self.control else '只允许发声')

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

    def frame(self, step, uses):
        """The pad frame for one step. Head and body are sent only if the plan moves them, so they rest after."""
        frame = dict(velocity=step.get('walk', ZERO_WALK), mouth=step.get('mouth', 0.),
                     wheee=step.get('sound') == 'wheee' or time.monotonic() < self.wheee_until, crow=False,
                     **self.profile())
        if 'head' in uses:
            frame['head'] = step.get('head', ZERO_HEAD)
        if 'body' in uses:
            frame['pose'] = step.get('body', REST_POSE)
        return frame

    async def loop(self, plan):
        uses = {key for step in plan for key in ('head', 'body') if key in step}
        try:
            for i, step in enumerate(plan):
                if step.get('skill'):
                    await self.send('pad_command', dict(actions=[step['skill']], **self.profile()), notify=False)
                if step.get('sound') == 'crow':
                    await self.send('pad_command', dict(actions=['chirp'], **self.profile()), notify=False)
                end, last = time.monotonic() + step['seconds'], i == len(plan) - 1
                while time.monotonic() < end or (last and time.monotonic() < self.wheee_until):
                    if not step.get('skill'):  # a skill drives the robot itself; frames would fight it
                        await self.send('pad_input', self.frame(step, uses), notify=True)
                    await asyncio.sleep(TICK)
            await self.send('pad_input', self.frame({}, uses), notify=True)  # back to rest, once
        except (ValueError, KeyError, asyncio.TimeoutError, OSError) as exc:
            if self.task is asyncio.current_task():
                self.error = str(exc) or type(exc).__name__
        finally:
            if self.task is asyncio.current_task():  # a cancelled loop must not clear a newer run
                self.plan = []

    def run(self, plan):
        wheee = self.wheee_until
        self.cancel(None)
        self.plan, self.error, self.wheee_until = plan, None, wheee  # a layered wheee outlives the old plan
        self.task = asyncio.create_task(self.loop(plan))

    def cancel(self, reason):
        if self.active():
            self.task.cancel()
            if reason:
                self.last = reason
        self.task = None  # inactive at once; the cancelled loop exits at its next await
        self.plan = []
        self.wheee_until = 0.

    def hear(self, plan):
        """Note how long the robot's own sounds in this plan last from now."""
        t, end = 0., 0.
        for step in plan:
            if step.get('sound') == 'crow':
                end = max(end, t + 1.)
            elif step.get('sound') == 'wheee':
                end = max(end, t + step['seconds'])
            t += step['seconds']
        if end:
            self.sound_until = max(self.sound_until, time.monotonic() + end)

    async def call(self, name, arguments):
        try:
            args = json.loads(arguments) if arguments else {}
            if not isinstance(args, dict):
                raise ValueError
        except ValueError:
            return '拒绝：参数不是 JSON 对象'
        if name == 'get_status':
            state = self.robot()
            return json.dumps(dict(状态=self.summary(), 电压=(state.get('system') or {}).get('voltage'),
                                   预设动作=(state.get('action') or {}).get('status'),
                                   正在执行=self.last if self.active() else None), ensure_ascii=False)
        if name == 'stop':
            was = self.active()
            self.cancel('模型停止')
            if was:
                try:
                    await self.send('pad_input', self.frame({}, ('head', 'body')), notify=True)
                except Refused:
                    pass
            return '已停止'
        if name not in FREE and not self.control:
            return '拒绝：没有打开“允许语音控制”，现在只能发声'
        try:
            if name == 'sound':
                if args.get('kind') == 'crow':
                    await self.send('pad_command', dict(actions=['chirp'], **self.profile()), notify=False)
                    self.hear([dict(seconds=1., sound='crow')])
                    return '已鸡鸣一声'
                if args.get('kind') != 'wheee':
                    return '拒绝：kind 只能是 crow 或 wheee'
                seconds = _clamp(args.get('seconds', 1.), .2, SOUND_SECONDS)
                self.profile()
                if not self.active():
                    self.run([dict(seconds=seconds)])
                self.wheee_until = time.monotonic() + seconds
                self.hear([dict(seconds=seconds, sound='wheee')])
                return '已开始：电音 %.1f 秒' % seconds
            raw, what = behaviour(name, args)
            if raw is None:
                return '拒绝：没有这个工具'
            plan = [_step(step) for step in raw]
            total = sum(step['seconds'] for step in plan)
            if total > PLAN_SECONDS:
                return '拒绝：总时长 %.1f 秒，超过 %g 秒，请拆短' % (total, PLAN_SECONDS)
            self.profile()  # fail now, not in the background
            self.run(plan)
            self.hear(plan)
            self.last = what
            return '已开始：%s，约 %.1f 秒' % (what, total)
        except Refused as exc:
            return '拒绝：机器人不接受这条指令：' + str(exc)
        except (TypeError, ValueError, AttributeError) as exc:
            return '拒绝：参数错误 ' + str(exc)
