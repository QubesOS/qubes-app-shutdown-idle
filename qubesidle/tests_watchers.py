#!/usr/bin/python3
# -*- encoding: utf8 -*-
#
# The Qubes OS Project, http://www.qubes-os.org
#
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

import asyncio
import struct
import types
import unittest
from unittest import mock

try:
    import xcffib
    from xcffib import xproto

    from . import idle_watcher_window
    from . import network_watcher
except ImportError as ex:
    # not installed when building the package
    raise unittest.SkipTest(str(ex))

WM_CHECK = "_NET_SUPPORTING_WM_CHECK"


async def reports_change(watcher, timeout=1):
    """Check if the watcher reports a state change within the timeout"""
    task = asyncio.create_task(watcher.wait_for_state_change())
    done, _ = await asyncio.wait([task], timeout=timeout)
    task.cancel()
    await task
    return bool(done)


class WindowWatcherTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        try:
            self.conn = xcffib.connect()
        except xcffib.ConnectionException:
            self.skipTest("no X server")
        self.addCleanup(self.conn.disconnect)
        self.screen = self.conn.get_setup().roots[0]

        # the watcher needs the Qubes helper window
        atom = self.conn.core.InternAtom(
            False, len(WM_CHECK), WM_CHECK).reply().atom
        prop = self.conn.core.GetProperty(
            False, self.screen.root, atom, xproto.Atom.WINDOW, 0, 1).reply()
        if not prop.value_len:
            self.conn.core.ChangeProperty(
                xproto.PropMode.Replace, self.screen.root, atom,
                xproto.Atom.WINDOW, 32, 1,
                struct.pack("=I", self.create_window()))
            self.sync()

    def sync(self):
        self.conn.core.GetInputFocus().reply()

    def create_window(self):
        window = self.conn.generate_id()
        self.conn.core.CreateWindow(
            0, window, self.screen.root, 10, 10, 50, 50, 0,
            xproto.WindowClass.InputOutput, self.screen.root_visual, 0, [])
        return window

    def map_window(self, window):
        self.conn.core.MapWindow(window)
        self.sync()

    def unmap_window(self, window):
        self.conn.core.UnmapWindow(window)
        self.sync()

    def get_watcher(self):
        watcher = idle_watcher_window.IdleWatcher()
        self.addCleanup(watcher.conn.disconnect)
        self.addCleanup(asyncio.get_running_loop().remove_reader,
                        watcher.conn.get_file_descriptor())
        if watcher.windows:
            self.skipTest("other windows are open")
        return watcher

    async def test_00_map_unmap(self):
        watcher = self.get_watcher()
        window = self.create_window()
        self.assertFalse(await reports_change(watcher))
        self.map_window(window)
        self.assertTrue(await reports_change(watcher))
        self.assertFalse(watcher.is_idle())
        self.assertFalse(await reports_change(watcher))
        self.unmap_window(window)
        self.assertTrue(await reports_change(watcher))
        self.assertTrue(watcher.is_idle())

    async def test_01_short_lived_window(self):
        watcher = self.get_watcher()
        window = self.create_window()
        self.map_window(window)
        self.unmap_window(window)
        self.assertTrue(watcher.is_idle())
        self.assertTrue(await reports_change(watcher))
        self.assertFalse(await reports_change(watcher))

    async def test_02_changes_while_not_waiting(self):
        watcher = self.get_watcher()
        window = self.create_window()
        for _ in range(3):
            self.map_window(window)
            await asyncio.sleep(0.1)
            self.unmap_window(window)
            await asyncio.sleep(0.1)
        self.assertTrue(await reports_change(watcher))
        self.assertFalse(await reports_change(watcher))


class NetworkWatcherTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = mock.patch.object(network_watcher, "pyudev")
        pyudev = patcher.start()
        self.addCleanup(patcher.stop)
        self.devices = ["lo", "eth0"]
        self.monitor = pyudev.Monitor.from_netlink.return_value
        list_devices = pyudev.Context.return_value.list_devices
        list_devices.return_value.match_subsystem.side_effect = lambda _: [
            types.SimpleNamespace(sys_name=name) for name in self.devices]

    def event(self, watcher, action, name):
        if action == "add":
            self.devices.append(name)
        else:
            self.devices.remove(name)
        self.monitor.poll.return_value = types.SimpleNamespace(
            action=action, sys_name=name)
        watcher.device_event()

    async def reports_change(self, watcher):
        with mock.patch.object(asyncio.get_running_loop(), "add_reader"), \
                mock.patch.object(asyncio.get_running_loop(), "remove_reader"):
            return await reports_change(watcher, timeout=0.1)

    async def test_00_first_and_last_vif(self):
        watcher = network_watcher.NetworkWatcher()
        self.assertTrue(watcher.is_idle())
        self.assertFalse(await self.reports_change(watcher))

        self.event(watcher, "add", "vif1.0")
        self.assertTrue(await self.reports_change(watcher))
        self.assertFalse(watcher.is_idle())
        self.event(watcher, "add", "vif2.0")
        self.assertFalse(await self.reports_change(watcher))

        self.event(watcher, "remove", "vif1.0")
        self.assertFalse(await self.reports_change(watcher))
        self.event(watcher, "remove", "vif2.0")
        self.assertTrue(await self.reports_change(watcher))
        self.assertTrue(watcher.is_idle())

    async def test_01_vif_present_at_start(self):
        self.devices.append("vif1.0")
        watcher = network_watcher.NetworkWatcher()
        self.assertFalse(watcher.is_idle())
        self.event(watcher, "remove", "vif1.0")
        self.assertTrue(await self.reports_change(watcher))

    async def test_02_other_devices(self):
        watcher = network_watcher.NetworkWatcher()
        self.event(watcher, "add", "wlan0")
        self.event(watcher, "remove", "wlan0")
        self.assertFalse(await self.reports_change(watcher))
        self.monitor.poll.return_value = None
        watcher.device_event()
        self.assertFalse(await self.reports_change(watcher))


if __name__ == "__main__":
    unittest.main()
