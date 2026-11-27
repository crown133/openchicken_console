"""Exit a local console after its last browser connection closes."""
import asyncio

from aiohttp import web


class BrowserLifetime:
    def __init__(self, delay, exit_callback=None):
        self.delay = delay
        self.exit_callback = exit_callback or self.exit
        self.clients = set()
        self.timer = None
        self.closed = False

    @staticmethod
    def exit():
        print('Last browser closed; stopping console.', flush=True)
        raise web.GracefulExit()

    def connected(self, client):
        self.clients.add(client)
        if self.timer:
            self.timer.cancel()
            self.timer = None

    def disconnected(self, client):
        self.clients.discard(client)
        if self.delay > 0 and not self.closed and not self.clients and self.timer is None:
            self.timer = asyncio.get_running_loop().call_later(self.delay, self.exit_callback)

    async def close(self, app):
        self.closed = True
        if self.timer:
            self.timer.cancel()
            self.timer = None
