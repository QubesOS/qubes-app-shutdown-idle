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

import os
import asyncio
import subprocess
import importlib.metadata

TIMEOUT_SECONDS = 15 * 60


class IdlenessMonitor(object):
    def __init__(self):
        self.watchers = []
        self.watch_the_watchers = None

    def load_watchers(self):
        """
        Load IdleWatchers as defined by entry points named idle_watcher.

        :return: None
        """
        for entry_point in importlib.metadata.entry_points(
                group='qubes_idle_watcher'):
            self.add_watcher(entry_point.load()())

    def add_watcher(self, watcher):
        """
        Add an IdleWatcher; must be called at least once for the monitor to
        actually do something.

        :param watcher: an object implementing idle_watcher.IdleWatcher class
        :return: None
        """
        self.watchers.append(watcher)
        if self.watch_the_watchers:
            self.watch_the_watchers.set_result(True)
            self.watch_the_watchers = None

    async def monitor_idleness(self):
        """
        Main idleness detection routine. It watches for any state changes
        detected by watchers (supplied via add_watcher), and if a change is
        detected, the monitor checks if all watchers report idleness.
        If no, watching for state changes resumes.
        If yes, watching resumes with a timeout given by TIMEOUT_SECONDS; if
        timeout is exceeded without any state change events, the function
        returns. Any state change restarts the timeout, even if all watchers
        are idle again by the time they are checked.

        :return: None
        """
        loop = asyncio.get_running_loop()
        idle_since = None

        while True:
            if not self.watchers:
                self.watch_the_watchers = asyncio.Future()
                await self.watch_the_watchers

            if not all(w.is_idle() for w in self.watchers):
                idle_since = None
            elif idle_since is None:
                idle_since = loop.time()

            # If not idle, wait with a timeout too, to avoid possible watcher
            # bugs
            timeout = TIMEOUT_SECONDS
            if idle_since is not None:
                timeout -= loop.time() - idle_since
                if timeout <= 0:
                    return

            tasks = []
            for w in self.watchers:
                tasks.append(asyncio.create_task(w.wait_for_state_change()))

            done, pending = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
                timeout=timeout)

            for task in pending:
                task.cancel()
                await task

            for task in done:
                # raise the exception if the watcher failed
                task.result()

            if done:
                idle_since = None


async def wait_until_idle():
    """
    Load the watchers and wait until the VM is idle for TIMEOUT_SECONDS.

    The watchers register file descriptors in the current event loop when they
    are created, so this must happen in the loop that runs the monitor.

    :return: None
    """
    monitor = IdlenessMonitor()
    monitor.load_watchers()
    await monitor.monitor_idleness()


def main():
    """
    Main function.
    :return: None
    """

    # check if the correct service ('shutdown-idle') was enabled
    if not os.path.exists('/var/run/qubes-service/shutdown-idle'):
        return

    asyncio.run(wait_until_idle())

    try:
        subprocess.run(['systemctl', 'poweroff'], check=True)
    except subprocess.CalledProcessError:
        subprocess.run(['sudo', 'poweroff'])


if __name__ == '__main__':
    main()
