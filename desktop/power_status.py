"""Read-only desktop power context for recordings. No fan or power controls."""
from pathlib import Path
from gi.repository import Gio, GLib

from desktop.diagnostics import POWER_PROFILES

UPOWER = 'org.freedesktop.UPower'
PROFILES = 'org.freedesktop.UPower.PowerProfiles'
LEGACY = 'net.hadess.PowerProfiles'


def cpu_frequency_mhz(root=Path('/sys/devices/system/cpu/cpufreq')):
    """Highest reported current policy frequency in MHz. No estimate if missing."""
    highest = 0
    try:
        for path in root.glob('policy[0-9]*/scaling_cur_freq'):
            try:
                khz = int(path.read_text(encoding='ascii').strip())
            except (OSError, ValueError):
                continue
            if 1000 <= khz <= 10000000:
                highest = max(highest, khz)
    except OSError:
        return None
    return (highest + 500)//1000 if highest else None


class PowerStatus:
    """Watch system services asynchronously. Sample only GIO's local cache."""

    def __init__(self):
        self.proxies = {}
        flags = (Gio.DBusProxyFlags.DO_NOT_AUTO_START |
                 Gio.DBusProxyFlags.GET_INVALIDATED_PROPERTIES)
        for name in (UPOWER, PROFILES, LEGACY):
            path = '/' + name.replace('.', '/')
            try:
                Gio.DBusProxy.new_for_bus(Gio.BusType.SYSTEM, flags, None, name, path,
                                          name, None, self._ready, name)
            except GLib.Error:
                continue

    def _ready(self, _source, result, name):
        try:
            self.proxies[name] = Gio.DBusProxy.new_for_bus_finish(result)
        except GLib.Error:
            # Missing system services must never interrupt the fan session.
            self.proxies.pop(name, None)

    def _property(self, name, key, signature):
        proxy = self.proxies.get(name)
        if proxy is None or not proxy.get_name_owner() or proxy.get_connection().is_closed():
            return None
        value = proxy.get_cached_property(key)
        if value is not None and value.get_type_string() == signature:
            return value.unpack()
        return None

    def snapshot(self):
        battery = self._property(UPOWER, 'OnBattery', 'b')
        source = None if battery is None else ('Battery' if battery else 'AC')
        profile = self._property(PROFILES, 'ActiveProfile', 's')
        if profile is None:
            profile = self._property(LEGACY, 'ActiveProfile', 's')
        return dict(power_source=source, cpu_freq_mhz=cpu_frequency_mhz(),
                    power_profile=profile if profile in POWER_PROFILES else None)
