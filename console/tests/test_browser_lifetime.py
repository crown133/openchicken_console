import asyncio
import unittest

from host.browser_lifetime import BrowserLifetime


class BrowserLifetimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_first_browser_then_exits_after_last(self):
        exited = asyncio.Event()
        lifetime = BrowserLifetime(.01, exited.set)
        await asyncio.sleep(.02)
        self.assertFalse(exited.is_set())
        lifetime.connected('monitor')
        lifetime.connected('commissioning')
        lifetime.disconnected('monitor')
        await asyncio.sleep(.02)
        self.assertFalse(exited.is_set())
        lifetime.disconnected('commissioning')
        await asyncio.wait_for(exited.wait(), .5)

    async def test_refresh_cancels_exit(self):
        exited = asyncio.Event()
        lifetime = BrowserLifetime(.01, exited.set)
        lifetime.connected('old')
        lifetime.disconnected('old')
        lifetime.connected('new')
        await asyncio.sleep(.02)
        self.assertFalse(exited.is_set())
        lifetime.disconnected('new')
        await asyncio.wait_for(exited.wait(), .5)

    async def test_disabled_and_shutdown(self):
        exited = asyncio.Event()
        lifetime = BrowserLifetime(0, exited.set)
        lifetime.connected('page')
        lifetime.disconnected('page')
        self.assertIsNone(lifetime.timer)
        lifetime.delay = .01
        lifetime.connected('page')
        lifetime.disconnected('page')
        await lifetime.close(None)
        await asyncio.sleep(.02)
        self.assertFalse(exited.is_set())
