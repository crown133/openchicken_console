"""Bounded notification delivery. Each continuous lane retains only its latest target."""
import asyncio
import math
import time
from protocol.pad import calls as pad_calls
from protocol.runtime import command


class ControlStream:
    def __init__(self, rpc_factory, profile, report, gate=lambda: None):
        self.rpcs = {name: rpc_factory() for name in ('move', 'aux', 'buttons')}
        self.profile, self.report = profile, report
        self.queues = {name: asyncio.Queue(maxsize=8 if name == 'buttons' else 1)
                       for name in self.rpcs}
        self.tasks = {}
        self.generation = 0
        self.gate = gate

    def submit(self, kind, payload):
        self.gate()
        deadline = payload.get('deadline')
        if type(deadline) not in (float, int) or not math.isfinite(deadline) or not 0 < deadline-time.monotonic() <= .25:
            raise ValueError('Input expired; discarded')
        clean = {k: v for k, v in payload.items() if k != 'deadline'}
        calls = pad_calls(kind, payload, self.profile()) if kind in ('pad_input', 'pad_command') else [command(kind, clean)]
        if kind == 'pad_input':
            self.put('move', (kind, deadline, calls[:1]))
            self.put('aux', (kind, deadline, calls[1:]))
        else:
            lane = 'move' if kind == 'drive' else 'aux' if kind in ('head', 'mouth') else 'buttons'
            self.put(lane, (kind, deadline, calls))

    def put(self, lane, item):
        queue = self.queues[lane]
        if queue.full():
            if lane == 'buttons':
                raise ValueError('Action queue busy; action not queued or retried')
            queue.get_nowait()
        queue.put_nowait(item)
        if lane not in self.tasks:
            self.tasks[lane] = asyncio.create_task(self.worker(lane, self.generation))

    async def worker(self, lane, generation):
        queue, rpc = self.queues[lane], self.rpcs[lane]
        while True:
            kind, deadline, calls = await queue.get()
            try:
                for method, params in calls:
                    self.gate()
                    remaining = deadline-time.monotonic()
                    if remaining <= 0 or generation != self.generation:
                        break
                    await asyncio.wait_for(rpc.call(method, params), remaining)
            except (OSError, ValueError, asyncio.TimeoutError) as exc:
                self.report(kind, str(exc) or f'{lane} IPC deadline exceeded')

    async def clear(self):
        # Cancel in-flight RPCs before a stop/init/ownership transition; never replay them.
        self.generation += 1
        tasks = list(self.tasks.values())
        self.tasks.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for queue in self.queues.values():
            while not queue.empty():
                queue.get_nowait()
        await asyncio.gather(*(rpc.close() for rpc in self.rpcs.values()))
