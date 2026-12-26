"""Give the frontend a short opportunity to restore before logind sleeps."""
import os
from gi.repository import Gio, GLib

SERVICE = 'org.freedesktop.login1'
MANAGER = SERVICE + '.Manager'
PATH = '/org/freedesktop/login1'


class SleepGuard:
    def __init__(self, prepare, wake=None):
        self.wake = wake
        self.prepare = prepare
        self.fd = None
        self.bus = None
        self.subscriptions = []

    def acquire(self):
        if self.fd is not None:
            return True
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            for name in ('PrepareForSleep', 'PrepareForShutdown'):
                self.subscriptions.append(self.bus.signal_subscribe(
                    SERVICE, MANAGER, name, PATH, None,
                    Gio.DBusSignalFlags.NONE, self.signal))
            reply, descriptors = self.bus.call_with_unix_fd_list_sync(
                SERVICE, PATH, MANAGER, 'Inhibit',
                GLib.Variant('(ssss)', ('sleep:shutdown', 'DragonBreath',
                             'Restore automatic fan control', 'delay')),
                GLib.VariantType.new('(h)'), Gio.DBusCallFlags.NONE, 1000, None, None)
            self.fd = descriptors.get(reply.unpack()[0])
            return True
        except (GLib.Error, OSError, AttributeError, TypeError):
            self.release()
            return False

    def signal(self, bus, sender, path, interface, name, parameters, *_):
        preparing = parameters.unpack()[0]
        if self.wake and name == 'PrepareForShutdown' and preparing:
            self.prepare(shutdown=True)
        elif self.wake and name == 'PrepareForSleep' and not preparing:
            self.wake()
        elif preparing and self.fd is not None:
            self.prepare()

    def release(self):
        for sub in self.subscriptions:
            self.bus.signal_unsubscribe(sub)
        self.subscriptions.clear()
        self.drop_delay()

    def drop_delay(self):
        """Keep listening for the matching resume signal."""
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
