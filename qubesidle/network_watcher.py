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

import asyncio
import pyudev
from . import idle_watcher


class NetworkWatcher(idle_watcher.IdleWatcher):
    def __init__(self):
        super().__init__()

        self.context = pyudev.Context()
        self.monitor = pyudev.Monitor.from_netlink(self.context)
        self.monitor.filter_by("net")
        # start before listing the devices, to not miss any change
        self.monitor.start()

        # stays set if a change happens while nobody waits for it
        self.state_changed = asyncio.Event()

        self.devices = set()
        self.init_device_list()

    async def wait_for_state_change(self):
        """
        Watching for events on udev network devices; if an event is adding or
        removing a network device whose name starts with 'vif', the method
        returns.

        :return: None
        """
        loop = asyncio.get_running_loop()
        loop.add_reader(self.monitor.fileno(), self.device_event)

        try:
            await self.state_changed.wait()
        except asyncio.CancelledError:
            return
        finally:
            loop.remove_reader(self.monitor.fileno())
        self.state_changed.clear()

    def is_idle(self):
        """
        Check if current VM does not have any network interfaces named 'vif*'.

        :return: `True` if VM is idle, `False` otherwise
        """
        dev_list = self.context.list_devices().match_subsystem('net')
        for dev in dev_list:
            if dev.sys_name.startswith('vif'):
                return False
        return True

    def init_device_list(self):
        dev_list = self.context.list_devices().match_subsystem('net')
        for dev in dev_list:
            if dev.sys_name.startswith('vif'):
                self.devices.add(dev.sys_name)

    def device_event(self):
        dev = self.monitor.poll(timeout=0)

        if dev is None or not dev.sys_name.startswith('vif'):
            return

        if dev.action == 'add':
            if not self.devices:
                self.state_changed.set()
            self.devices.add(dev.sys_name)
        elif dev.action == 'remove' and dev.sys_name in self.devices:
            self.devices.discard(dev.sys_name)
            if not self.devices:
                self.state_changed.set()
