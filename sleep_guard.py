"""Give the frontend a short opportunity to restore before logind sleeps."""
import os
from gi.repository import Gio, GLib

SERVICE = 'org.freedesktop.login1'
MANAGER = SERVICE + '.Manager'
PATH = '/org/freedesktop/login1'


class SleepGuard:
    def __init__(self, prepare):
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
        if self.fd is not None and parameters.unpack()[0]:
            self.prepare()

    def release(self):
        for sub in self.subscriptions:
            self.bus.signal_unsubscribe(sub)
        self.subscriptions.clear()
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
