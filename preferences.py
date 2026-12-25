"""Per-user profiles and opt-in session startup. Never imported by the EC helper."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile

from gl63_control.profiles import curves

LEGACY_START = """[Desktop Entry]
Type=Application
Name=DragonBreath
Exec=/usr/bin/dragonbreath
TryExec=/usr/bin/dragonbreath
Terminal=false
Comment=Open the cooling dashboard without connecting to hardware
"""
START = LEGACY_START.replace("\nExec=/usr/bin/dragonbreath\n",
                             "\nExec=/usr/bin/dragonbreath --tray\n").replace(
    "Open the cooling dashboard", "Start DragonBreath in the tray")
PRESETS = ('quiet', 'steady', 'performance', 'custom')
RESERVED = ('balanced', 'automatic', 'cooler boost')


@contextmanager
def atomic_output(path, binary=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = {'mode': 'wb'} if binary else {'mode': 'w', 'encoding': 'utf-8', 'newline': ''}
    with tempfile.NamedTemporaryFile(**mode, dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            yield f
            f.flush()
            os.fsync(f.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def atomic_text(path, text):
    with atomic_output(path) as output:
        output.write(text)


def validate(name, pair):
    if (not isinstance(name, str) or not 1 <= len(name) <= 32 or
            not name.isprintable() or name.strip() != name or name.casefold() in PRESETS):
        raise ValueError('Use a unique name of 1–32 characters, distinct from the presets.')
    if not isinstance(pair, (tuple, list)) or len(pair) != 2:
        raise ValueError('Expected CPU and GPU settings.')
    return [list(row) for row in curves(*pair)]


class Preferences:
    def __init__(self, base=None):
        config = Path(base or os.getenv('XDG_CONFIG_HOME') or Path.home()/'.config')
        self.path = config/'dragonbreath'/'profiles.json'
        self.settings = self.path.with_name('settings.json')
        self.login = config/'autostart'/'io.github.gl63.DragonBreath.desktop'

    def load(self):
        return {key: pair for key, (pair, _) in self.profiles().items()}

    def profiles(self):
        # Plain pairs from older versions always leave Turbo alone.
        if not self.path.exists():
            return {}
        if self.path.stat().st_size > 65536:
            raise ValueError('Profiles file is too large.')
        rows = json.loads(self.path.read_text(encoding='utf-8'))
        if not isinstance(rows, dict) or len(rows) > 40:
            raise ValueError('Invalid profiles file.')
        result = {}
        names = {key.casefold() for key in rows}
        for key, value in rows.items():
            limited = isinstance(value, dict)
            if limited:
                if set(value) != {'curves', 'disable_turbo'} or value['disable_turbo'] is not True:
                    raise ValueError('Invalid saved Turbo option.')
                value = value['curves']
            pair = validate(key, value)
            if key.casefold() in RESERVED:
                # A pre-upgrade custom name must never masquerade as a preset.
                alias = key + ' (custom)'
                i = 2
                while alias.casefold() in names:
                    alias = f'{key} (custom {i})'
                    i += 1
                names.add(alias.casefold())
                key = alias
            result[key] = (pair, limited)
        return result

    def save(self, key, pair, disable_turbo=False):
        rows = self.profiles()
        if type(disable_turbo) is not bool or not isinstance(key, str) or key.casefold() in RESERVED:
            raise ValueError('Use a name distinct from the presets and a valid Turbo option.')
        if len(rows) >= 40:
            raise ValueError('Remove a profile before saving another.')
        if any(key.casefold() == name.casefold() for name in rows):
            raise ValueError('That name is already in use. Choose another or remove it first.')
        rows[key] = (validate(key, pair), disable_turbo)
        self._commit(rows)

    def remove(self, key):
        rows = self.profiles()
        if key in rows:
            del rows[key]
            self._commit(rows)

    def _commit(self, rows):
        values = {key: dict(curves=pair, disable_turbo=True) if limited else pair
                  for key, (pair, limited) in rows.items()}
        atomic_text(self.path, json.dumps(values, indent=2, ensure_ascii=False)+'\n')

    def choices(self):
        if not self.settings.exists():
            return 'Quiet', True, True
        if self.settings.stat().st_size > 4096:
            raise ValueError('Settings file is too large.')
        data = json.loads(self.settings.read_text(encoding='utf-8'))
        if (type(data) is not dict or set(data) != {'profile','allow_stop','disable_turbo'}
                or type(data['profile']) is not str or not 1 <= len(data['profile']) <= 32
                or not data['profile'].isprintable() or type(data['allow_stop']) is not bool
                or type(data['disable_turbo']) is not bool):
            raise ValueError('Invalid saved settings.')
        return data['profile'], data['allow_stop'], data['disable_turbo']

    def remember(self, name, stop, disable):
        atomic_text(self.settings, json.dumps(dict(profile=name,allow_stop=stop,disable_turbo=disable))+'\n')

    def migrate_login(self):
        # Only upgrade an opt-in entry created verbatim by an earlier release.
        if (self.login.is_file() and not self.login.is_symlink()
                and self.login.read_bytes() == LEGACY_START.encode()):
            self.startup(True)

    def startup(self, enabled):
        if self.login.exists() and self.login.read_bytes() not in (START.encode(), LEGACY_START.encode()):
            raise ValueError('The login entry was modified outside DragonBreath.')
        if enabled:
            atomic_text(self.login, START)
        else:
            self.login.unlink(missing_ok=True)
