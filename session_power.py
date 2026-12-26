"""Opt-in power events for an existing desktop session only."""
from dataclasses import asdict, dataclass
import json
import time

from gi.repository import GLib

import controller as core
from preferences import atomic_text

TARGETS = ('Keep current', *core.profiles.BUILTINS)
SOURCES = ('AC', 'Battery')


@dataclass(frozen=True)
class Rules:
    resume: bool = False
    switch: bool = False
    ac: str = 'Balanced'
    battery: str = 'Quiet'

    def __post_init__(self):
        if (type(self.resume) is not bool or type(self.switch) is not bool or
                self.ac not in TARGETS or self.battery not in TARGETS):
            raise ValueError('Invalid power preferences.')

    @classmethod
    def load(cls, path):
        try:
            with path.open(encoding='utf-8') as stream:
                data = json.loads(stream.read(1025))
                if stream.read(1) or set(data) != set(cls.__annotations__):
                    return cls()
                return cls(**data)
        except (OSError, ValueError, TypeError, RecursionError):
            return cls()

    def target(self, source, current):
        if not self.switch or source not in SOURCES:
            return current
        target = self.ac if source == 'AC' else self.battery
        return current if target == TARGETS[0] else target


class SourceChange:
    """A first reading establishes a baseline. Consume each stable edge once."""
    def __init__(self):
        self.stable = self.candidate = None

    def observe(self, source, now):
        if source not in SOURCES:
            self.stable = self.candidate = None
        elif self.stable is None or self.stable == source:
            self.stable, self.candidate = source, None
        elif self.candidate != source:
            self.candidate, self.since = source, now
        elif now - self.since >= 3:
            self.stable, self.candidate = source, None
            return True
        return False


@dataclass
class Resume:
    profile: str
    source: str | None
    stage: str = 'parking'
    after: str | None = None
    retries: int = 0


def eligible(name, sample):
    return name in core.profiles.BUILTINS and (name == 'Quiet' or name in sample.get('validated', ()))


class SessionPower:
    def __init__(self, app):
        self.app = app
        self.path = app.prefs.path.with_name('power.json')
        self.rules = Rules.load(self.path)
        self.reset()

    def reset(self):
        self.edge = SourceChange()
        self.plan = self.switch_source = None
        self.note = ''

    def save(self, rules):
        atomic_text(self.path, json.dumps(asdict(rules)) + '\n')
        self.rules = rules
        self.reset()

    def source(self):
        power = self.app.power
        return power.snapshot().get('power_source') if power else None

    def prepare(self):
        a = self.app
        current = a.active_profile()
        if (not self.rules.resume or a.demo or not a.can_switch() or a.guard.fd is None
                or not eligible(current, a.sample)):
            return False
        self.plan = Resume(current, self.source())
        a.win.set_sensitive(False)
        a.command('park')
        return True

    def parked(self, sample):
        a = self.app
        if not self.plan or self.plan.stage != 'parking' or not sample.get('parked'):
            a.disconnect('Could not confirm restoration before sleep.')
            return False
        self.plan.stage = 'parked'
        a.guard.drop_delay()
        return True

    def resume(self):
        a = self.app
        plan = self.plan
        if not plan:
            return
        if plan.stage != 'parked':
            a.disconnect('Sleep sequence interrupted. Reconnect to check cooling.')
            return
        a.guard.release()
        if not a.guard.acquire():
            a.disconnect('Sleep safeguard unavailable. Profile left off.')
            return
        plan.stage = 'settling'
        plan.after = self.source()
        GLib.timeout_add(3000, self.check_wake, plan)

    def check_wake(self, plan):
        a = self.app
        if plan is self.plan and plan.stage == 'settling':
            # UPower may publish a charger change after logind reports wake.
            if self.rules.switch and plan.retries < 2:
                source = self.source()
                if source not in SOURCES or source != plan.after:
                    plan.after = source
                    plan.retries += 1
                    return True
            plan.stage = 'checking'
            a.last = time.monotonic()
            a.command('wake')
        return False

    def awake(self, sample, source):
        a = self.app
        plan = self.plan
        if not plan or plan.stage != 'checking' or not sample.get('awake'):
            a.disconnect('Wake checks failed. Reconnect to check cooling.')
            return
        self.reset()
        a.win.set_sensitive(True)
        target = plan.profile
        if self.rules.switch and source != plan.source:
            target = self.rules.target(source, target)
        if (a.ready_to_start() and a.control and a.guard.fd is not None
                and eligible(target, sample) and
                (not self.rules.switch or (source in SOURCES and source == plan.after))):
            a.start_target(target, 'apply')
        else:
            self.note = 'Resume skipped. Check power, readings and profile eligibility.'
            a.end_control('sleep')
            a.win.present()

    def observe(self, source, reply):
        a = self.app
        if (a.demo or not self.rules.switch or self.plan or
                (a.sample or {}).get('active') != 'apply' or reply == 'apply'):
            self.edge = SourceChange()
            if reply == 'apply':
                self.note = ''
                self.edge.observe(source, time.monotonic())
            return
        if not self.edge.observe(source, time.monotonic()):
            return
        self.note = ''
        current = a.active_profile()
        target = self.rules.target(source, current)
        if target == current or not eligible(current, a.sample):
            return
        if not eligible(target, a.sample):
            self.note = f'{source} switch skipped. Test {target} before use.'
            return
        if not a.can_switch() or a.tray_prompt or a.preview or a.drag or a.guard.fd is None:
            self.note = f'{source} switch skipped. Kept {current}.'
            return
        self.switch_source = source
        a.begin_switch(target, 'apply')

    def confirm_switch(self, source, target):
        expected, self.switch_source = self.switch_source, None
        if not expected:
            return True
        if expected == source and eligible(target, self.app.sample) and self.app.ready_to_start():
            return True
        self.note = 'Switch cancelled. Check power and readings before applying again.'
        self.app.win.present()
        return False
