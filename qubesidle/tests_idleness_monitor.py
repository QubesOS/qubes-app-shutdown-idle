#!/usr/bin/python3
# -*- encoding: utf8 -*-
#
# The Qubes OS Project, http://www.qubes-os.org
#
# Copyright (C) 2018 Marta Marczykowska-Górecka
#                               <marmarta@invisiblethingslab.com>
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, see <http://www.gnu.org/licenses/>.

import unittest
import asyncio
from unittest import mock
from . import idleness_monitor
from . import idle_watcher

TEST_TIMEOUT = 15
LOOP_TIMEOUT = 5
class IdleWatcherAlwaysIdle(idle_watcher.IdleWatcher):
    def __init__(self):
        super().__init__()

    async def wait_for_state_change(self):
        try:
            await asyncio.sleep(100000000000)
        except asyncio.CancelledError:
            return

    def is_idle(self):
        return True


class IdleWatcherIdleAfter3s(idle_watcher.IdleWatcher):
    def __init__(self):
        super().__init__()
        self.state = False

    async def wait_for_state_change(self):
        try:
            if not self.state:
                await asyncio.sleep(3)
            else:
                await asyncio.sleep(1000000)
            self.state = True
            return
        except asyncio.CancelledError:
            return

    def is_idle(self):
        return self.state


class IdleWatcherIdleStateChange(idle_watcher.IdleWatcher):
    def __init__(self):
        super().__init__()

    async def wait_for_state_change(self):
        try:
            await asyncio.sleep(1)
            return
        except asyncio.CancelledError:
            return

    def is_idle(self):
        return False


class IdleWatcherShortChanges(idle_watcher.IdleWatcher):
    """State changes 3 times, but is idle again before it gets checked"""
    def __init__(self):
        super().__init__()
        self.changes = 3

    async def wait_for_state_change(self):
        try:
            await asyncio.sleep(0.5 if self.changes else 1000000)
            self.changes -= 1
        except asyncio.CancelledError:
            return

    def is_idle(self):
        return True


class IdleWatcherSameLoop(IdleWatcherAlwaysIdle):
    """Must be created in the event loop that later waits for changes"""
    def __init__(self):
        super().__init__()
        self.loop = asyncio.get_event_loop()

    async def wait_for_state_change(self):
        if self.loop is not asyncio.get_running_loop():
            raise RuntimeError("created in a different event loop")
        await super().wait_for_state_change()


class IdleWatcherBroken(idle_watcher.IdleWatcher):
    async def wait_for_state_change(self):
        raise ValueError("broken watcher")

    def is_idle(self):
        return True


class MonitorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Initialize event loop for Python 3.14 compatibility
        asyncio.set_event_loop(asyncio.new_event_loop())
        idleness_monitor.TIMEOUT_SECONDS = LOOP_TIMEOUT
        self.monitor = idleness_monitor.IdlenessMonitor()

    async def test_00_no_watcher(self):
        task  = asyncio.create_task(self.monitor.monitor_idleness())
        done, pending = await asyncio.wait([task], timeout=TEST_TIMEOUT)
        for p in pending:
            p.cancel()
        self.assertEqual(len(done), 0)

    async def test_01_always_idle(self):
        watcher = IdleWatcherAlwaysIdle()
        self.monitor.add_watcher(watcher)
        task  = asyncio.create_task(self.monitor.monitor_idleness())
        done, pending = await asyncio.wait([task], timeout=TEST_TIMEOUT)
        self.assertEqual(len(done), 1)

    async def test_02_idle_after_3s_2s(self):
        watcher = IdleWatcherIdleAfter3s()
        self.monitor.add_watcher(watcher)
        task  = asyncio.create_task(self.monitor.monitor_idleness())
        done, pending = await asyncio.wait([task], timeout=2)
        self.assertEqual(len(done), 0)

    async def test_03_idle_after_3s_10s(self):
        watcher = IdleWatcherIdleAfter3s()
        self.monitor.add_watcher(watcher)
        task  = asyncio.create_task(self.monitor.monitor_idleness())
        done, pending = await asyncio.wait([task], timeout=TEST_TIMEOUT)
        self.assertEqual(len(done), 1)

    async def test_04_idle_after_3s_two_watchers(self):
        watcher = IdleWatcherIdleAfter3s()
        watcher2 = IdleWatcherAlwaysIdle()

        self.monitor.add_watcher(watcher)
        self.monitor.add_watcher(watcher2)

        task  = asyncio.create_task(self.monitor.monitor_idleness())
        done, pending = await asyncio.wait([task], timeout=TEST_TIMEOUT)
        self.assertEqual(len(done), 1)

    async def test_05_never_idle_state_change(self):
        watcher = IdleWatcherIdleStateChange()

        self.monitor.add_watcher(watcher)

        task  = asyncio.create_task(self.monitor.monitor_idleness())
        done, pending = await asyncio.wait([task], timeout=TEST_TIMEOUT)
        self.assertEqual(len(done), 0)

    async def test_06_short_changes_restart_timeout(self):
        idleness_monitor.TIMEOUT_SECONDS = 1
        self.monitor.add_watcher(IdleWatcherShortChanges())

        loop = asyncio.get_running_loop()
        start = loop.time()
        await asyncio.wait_for(
            self.monitor.monitor_idleness(), timeout=TEST_TIMEOUT)
        # last change after 1.5s
        self.assertGreater(loop.time() - start, 2.4)

    async def test_07_broken_watcher(self):
        self.monitor.add_watcher(IdleWatcherBroken())
        with self.assertRaises(ValueError):
            await asyncio.wait_for(
                self.monitor.monitor_idleness(), timeout=TEST_TIMEOUT)


class MainTest(unittest.TestCase):
    @mock.patch("os.path.exists", return_value=True)
    @mock.patch("subprocess.run")
    def test_00_watchers_use_running_loop(self, mock_run, _mock_exists):
        def load_watchers(monitor):
            monitor.add_watcher(IdleWatcherSameLoop())

        with mock.patch.object(idleness_monitor, "TIMEOUT_SECONDS", 1), \
                mock.patch.object(idleness_monitor.IdlenessMonitor,
                                  "load_watchers", load_watchers):
            idleness_monitor.main()
        mock_run.assert_called_once_with(["systemctl", "poweroff"], check=True)


if __name__ == "__main__":
    unittest.main()
