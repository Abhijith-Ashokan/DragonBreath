"""Opt-in power events for an existing desktop session only."""
from dataclasses import asdict, dataclass
import json
import time
import os
import re

from gi.repository import GLib

import controller as core
from desktop.diagnostics import POWER_PROFILES
from desktop.preferences import atomic_text

KEEP = 'Keep current'
LAST = 'Last selection'
CUSTOM = 'Custom · '
TARGETS = (KEEP, *core.profiles.BUILTINS)
SOURCES = ('AC', 'Battery')
MODES = ('saver', 'normal', 'fast')


APP_KEYS = ('app_quiet', 'app_balanced', 'app_steady', 'app_performance')


def running_target(rules, proc='/proc'):
    """Only match basenames of this user's executable links. No command lines."""
    wanted = [(getattr(rules, key), key[4:].title()) for key in APP_KEYS if getattr(rules, key)]
    if not rules.applications or not wanted:
        return KEEP
    uid = os.getuid()
    found = set()
    try:
        with os.scandir(proc) as entries:
            for entry in entries:
                if not entry.name.isdecimal():
                    continue
                try:
                    if entry.stat(follow_symlinks=False).st_uid == uid:
                        found.add(os.path.basename(os.readlink(entry.path+'/exe')))
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    continue
    except OSError:
        return None
    return next((target for name, target in wanted if name in found), KEEP)


def valid_target(key):
    return isinstance(key, str) and (key in TARGETS or (
        key.startswith(CUSTOM) and 1 <= len(key[len(CUSTOM):]) <= 32 and key.isprintable()))


@dataclass(frozen=True)
class Rules:
    resume: bool = False
    switch: bool = False
    ac: str = 'Balanced'
    battery: str = 'Quiet'
    desktop: bool = False
    saver: str = 'Quiet'
    normal: str = 'Balanced'
    fast: str = 'Performance'
    startup: str = LAST
    limit_balanced: bool = False
    limit_steady: bool = False
    limit_performance: bool = False
    return_boost: bool = False
    prompt_login: bool = False
    applications: bool = False
    app_quiet: str = ''
    app_balanced: str = ''
    app_steady: str = ''
    app_performance: str = ''

    def __post_init__(self):
        names = [getattr(self, k) for k in APP_KEYS]
        if (any(type(name) is not str or not re.fullmatch(r'[A-Za-z0-9_.+ -]{0,64}', name)
                or name != name.strip() for name in names)
                or len(set(names)-{''}) != sum(bool(n) for n in names)):
            raise ValueError('Enter distinct executable names without paths.')
        if (any(type(flag) is not bool for flag in (self.resume, self.switch, self.desktop,
                self.return_boost, self.prompt_login, self.applications,
                self.limit_balanced, self.limit_steady, self.limit_performance))
                or not all(valid_target(k) for k in (self.ac, self.battery, self.saver, self.normal, self.fast))
                or (self.startup != LAST and (self.startup == KEEP or not valid_target(self.startup)))):
            raise ValueError('Invalid power preferences.')

    @classmethod
    def load(cls, path):
        try:
            with path.open(encoding='utf-8') as stream:
                data = json.loads(stream.read(4097))
                if (stream.read(1) or not isinstance(data, dict) or
                        set(data) not in ({'resume','switch','ac','battery'}, set(cls.__annotations__),
                        set(cls.__annotations__)-set(APP_KEYS)-{'return_boost','prompt_login','applications'})):
                    return cls()
                return cls(**data)
        except (OSError, ValueError, TypeError, RecursionError):
            return cls()

    def limited(self, name):
        return {'Balanced': self.limit_balanced, 'Steady': self.limit_steady,
                'Performance': self.limit_performance}.get(name, False)

    def inputs(self, source, mode):
        return (source if self.switch and source in SOURCES else None,
                mode if self.desktop and mode in POWER_PROFILES else None)

    def target(self, before, after):
        # One settled change produces at most one handoff. A desktop change
        # wins if explicitly mapped. Unknown -> known is only a baseline.
        source, mode = after
        if mode and before[1] and before[1] != mode:
            choice = getattr(self, MODES[POWER_PROFILES.index(mode)])
            if choice != KEEP:
                return choice
        if source and before[0] and before[0] != source:
            return self.ac if source == 'AC' else self.battery
        return KEEP


class SourceChange:
    """Debounce the enabled signals together to avoid two rapid switches."""
    def __init__(self):
        self.baseline = self.candidate = None

    @property
    def stable(self):
        return self.baseline[0] if self.baseline else None

    def observe(self, source, now, mode=None):
        value = (source if source in SOURCES else None, mode if mode in POWER_PROFILES else None)
        if self.baseline is None:
            self.baseline = value
        # A lost service must not produce an artificial edge on reconnect.
        self.baseline = tuple(old if old and new else new for old, new in zip(self.baseline, value))
        if self.baseline == value:
            self.candidate = None
        elif self.candidate != value:
            self.candidate, self.since = value, now
        elif now - self.since >= 3:
            self.baseline, self.candidate = value, None
            return True
        return False


@dataclass
class DeferredSwitch:
    inputs: tuple
    current: str | tuple
    target: str | tuple
    cool_since: float | None = None
    previous: str | tuple | None = None


@dataclass
class Resume:
    profile: str | tuple
    before: tuple
    stage: str = 'parking'
    after: tuple | None = None
    retries: int = 0
    app_previous: str | tuple | None = None


def eligible(target, sample, rules):
    if isinstance(target, tuple):
        _, pair, limited = target
        policy = 'custom-no-turbo' if limited else 'fixed'
        if 'custom_trials' in sample:
            return core.profiles.custom_key(pair, policy) in sample['custom_trials']
        return sample.get('approved') == pair and sample.get('approved_policy') == policy
    return target == 'Quiet' or (target in core.profiles.BUILTINS and target in sample.get('validated', ())
        and rules.limited(target) == (target in sample.get('limited_presets', ())))


class SessionPower:
    def __init__(self, app):
        self.app = app
        self.path = app.prefs.path.with_name('power.json')
        self.rules = Rules.load(self.path)
        self.reset()

    def reset(self):
        self.boost_return = None
        self.app_previous = self.app_candidate = self.app_baseline = self.app_transfer = None
        self.edge = SourceChange()
        self.plan = self.switch_source = self.deferred = self.pending_app = None
        self.note = ''

    def save(self, rules):
        atomic_text(self.path, json.dumps(asdict(rules)) + '\n')
        self.rules = rules
        self.reset()

    def saved(self):
        try:
            return self.app.prefs.profiles()
        except (OSError, ValueError, RecursionError):
            return {}

    def resolve(self, key):
        if key in core.profiles.BUILTINS:
            return key
        if key and key.startswith(CUSTOM):
            name = key[len(CUSTOM):]
            entry = self.saved().get(name)
            if entry:
                return (name, *entry)
        return None

    def current(self):
        a = self.app
        if (a.sample or {}).get('held_minimum'):
            return None
        current = a.active_profile()
        if current == 'Custom':
            if not a.saved_profile:
                return None
            target = self.resolve(CUSTOM + a.saved_profile[0])
            return target if target == (a.saved_profile[0], a.values, a.custom_limit) else None
        return current

    def valid(self, target, sample):
        if isinstance(target, tuple) and self.resolve(CUSTOM + target[0]) != target:
            return False
        return eligible(target, sample, self.rules)

    def snapshot(self):
        power = self.app.power
        snap = power.snapshot() if power else {}
        return snap.get('power_source'), snap.get('power_profile')

    def inputs(self):
        return self.rules.inputs(*self.snapshot())

    def arm_boost(self):
        self.boost_return = None
        if self.rules.return_boost and self.app.guard.fd is not None:
            current = self.current()
            if self.valid(current, self.app.sample):
                self.boost_return = (current, self.snapshot(), running_target(self.rules),
                                     self.app_previous)

    def after_boost(self, reply, source, mode):
        plan, self.boost_return = self.boost_return, None
        a = self.app
        s = a.sample
        if not plan or reply != 'read' or s.get('end_reason') != 'completed':
            return
        target, power, app_key, previous = plan
        if (a.control and a.proc and a.editable() and a.ready_to_start() and a.guard.fd is not None
                and not a.tray_prompt and not s.get('fault_sample') and self.valid(target, s)
                and all(core.checked(s.get(key, ()))[0] is not None
                        for key in ('cpu_periods','gpu_periods'))
                and power == (source, mode) and self.complete(self.rules.inputs(source, mode))
                and app_key is not None and running_target(self.rules) == app_key):
            a.start_target(target, 'apply')
            if a.waiting:
                self.app_transfer = previous
        else:
            self.note = 'Boost ended. Previous profile left off. Check readings and power.'

    def resume_target(self):
        a = self.app
        if not self.rules.resume or a.demo or not a.can_switch() or a.guard.fd is None:
            return None
        # current() already re-reads the exact saved curves and Turbo choice.
        current = self.current()
        return current if eligible(current, a.sample, self.rules) else None

    def prepare(self):
        a = self.app
        current = self.resume_target()
        if current is None:
            return False
        self.plan = Resume(current, self.snapshot(), app_previous=self.app_previous)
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
        plan.after = self.inputs()
        GLib.timeout_add(3000, self.check_wake, plan)

    def complete(self, inputs):
        return (not self.rules.switch or inputs[0]) and (not self.rules.desktop or inputs[1])

    def check_wake(self, plan):
        a = self.app
        if plan is self.plan and plan.stage == 'settling':
            latest = self.inputs()
            if plan.retries < 2 and (not self.complete(latest) or latest != plan.after):
                plan.after = latest
                plan.retries += 1
                return True
            plan.stage = 'checking'
            a.last = time.monotonic()
            a.command('wake')
        return False

    def awake(self, sample, source, mode=None):
        a = self.app
        plan = self.plan
        if not plan or plan.stage != 'checking' or not sample.get('awake'):
            a.disconnect('Wake checks failed. Reconnect to check cooling.')
            return
        self.reset()
        a.win.set_sensitive(True)
        inputs = self.rules.inputs(source, mode)
        key = self.rules.target(self.rules.inputs(*plan.before), inputs)
        target = plan.profile if key == KEEP else self.resolve(key)
        if (a.ready_to_start() and a.control and a.guard.fd is not None
                and self.valid(target, sample) and self.complete(inputs) and inputs == plan.after):
            # A mapped power change owns the new run, even if it picked the same preset.
            a.start_target(target, 'apply')
            if key == KEEP and a.waiting:
                self.app_transfer = plan.app_previous
        else:
            self.note = 'Resume skipped. Check power, readings and profile eligibility.'
            a.end_control('sleep')
            a.win.present()

    def cancel_deferred(self):
        self.pending_app = None
        if self.deferred:
            self.deferred = None
            self.note = ''

    def application_change(self, key, now):
        if key is None and self.app_previous:
            # Unknown is not an exit. Require a fresh, continuous observation.
            self.app_candidate = None
            return False
        if key is None or self.app_baseline is None:
            self.app_baseline, self.app_candidate = key, None
            return False
        if key == self.app_baseline:
            self.app_candidate = None
        elif key != self.app_candidate:
            self.app_candidate, self.app_since = key, now
        elif now-self.app_since >= 3:
            self.app_baseline, self.app_candidate = key, None
            return True
        return False

    def observe(self, source, reply, mode=None):
        a = self.app
        if (a.demo or not (self.rules.switch or self.rules.desktop or self.rules.applications) or self.plan or
                (a.sample or {}).get('active') != 'apply'):
            self.cancel_deferred()
            self.edge = SourceChange()
            self.app_previous = self.app_baseline = self.app_transfer = None
            return
        if reply == 'apply':
            self.cancel_deferred()
            self.edge = SourceChange()
            self.note = ''
        inputs = self.rules.inputs(source, mode)
        app_key = running_target(self.rules)
        expected = (*inputs, app_key)
        now = time.monotonic()
        if reply == 'apply':
            self.app_previous, self.app_transfer = self.app_transfer, None
            # Only an app-owned run has a return profile. Compare the first
            # fresh reading with the applied preset, even after sleep.
            self.app_baseline = self.current() if self.app_previous else None
            self.app_candidate = None
        # Cancel on the first conflicting reading, even before debounce.
        if self.deferred and expected != self.deferred.inputs:
            if (self.app_previous and self.deferred.inputs == (*inputs, KEEP)
                    and self.deferred.target == self.app_previous):
                # Even a brief restart interrupts an exit. Require a fresh
                # three seconds without the app before trying to return.
                self.app_baseline = self.deferred.current
                self.app_candidate = None
            self.cancel_deferred()
        # A brief restart can interrupt an exit before the charger settles.
        # Compare against the applied profile and qualify the next exit anew.
        if self.pending_app == KEEP and self.app_previous and app_key != KEEP:
            self.app_baseline = self.current()
            self.app_candidate = None
        app_changed = self.application_change(app_key, now)
        before = self.edge.baseline
        changed = self.edge.observe(inputs[0], now, inputs[1])
        key = self.rules.target(before, inputs) if changed else KEEP
        # An application can finish debouncing while the charger or desktop
        # is still settling. Retain the event only for this exact match.
        if self.pending_app is not None:
            app_changed = app_changed or app_key == self.pending_app
            self.pending_app = None
        if changed or app_changed:
            self.note = ''
            current = self.current()
            previous = None
            if key != KEEP:
                self.app_previous = None
                target = self.resolve(key)
            elif app_changed and self.complete(inputs):
                if self.edge.candidate:
                    if (a.switch_session_ready() and a.guard.fd is not None
                            and not (a.preview or a.tray_prompt or a.drag)):
                        self.pending_app = app_key
                    return
                if app_key == KEEP:
                    # A restart may cancel a hot return before it can apply.
                    # Only the confirmed handoff consumes the return profile.
                    target = self.app_previous
                    if not target:
                        return
                    key = target[0] if isinstance(target, tuple) else target
                else:
                    previous = self.app_previous or current
                    key = target = app_key
            else:
                return
            if target == current or not self.valid(current, a.sample):
                return
            if not self.valid(target, a.sample):
                self.note = f'Profile switch skipped. Check and test {key} before use.'
                return
            self.try_switch(DeferredSwitch(expected, current, target, previous=previous), now)
        elif self.deferred:
            self.try_switch(self.deferred, now)

    def try_switch(self, change, now):
        a = self.app
        s = a.sample
        # The only reason to wait is a valid high temperature. A heat warning
        # still takes priority over the pending status in the dashboard.
        stale = self.deferred and (change.current != self.current()
                or not self.valid(change.current, s) or not self.valid(change.target, s))
        if (stale or not a.switch_session_ready() or a.tray_prompt or a.preview or a.drag
                or a.guard.fd is None or core.temperature_fault(s)
                or (s.get('warning') and s['warning'] != core.heat_warning(s))):
            self.cancel_deferred()
            self.note = 'Power switch skipped. Kept the current profile.'
            return
        if s['cpu'] >= 70 or s['gpu'] >= 65:
            self.deferred = change
            change.cool_since = None
            name = change.target[0] if isinstance(change.target, tuple) else change.target
            self.note = f'{name} pending · Waiting for CPU below 70 °C and GPU below 65 °C for 3 s.'
            return
        if self.deferred:
            if change.cool_since is None:
                change.cool_since = now
            if now - change.cool_since < 3:
                return
            self.cancel_deferred()
        # One attempt only. The normal handoff verifies Automatic and checks
        # both the power inputs and the target again before applying.
        self.app_transfer = change.previous
        self.switch_source = change.inputs
        a.begin_switch(change.target, 'apply')

    def confirm_switch(self, source, target, mode=None):
        expected, self.switch_source = self.switch_source, None
        if not expected:
            return True
        if (expected == (*self.rules.inputs(source, mode), running_target(self.rules)) and self.valid(target, self.app.sample)
                and self.app.ready_to_start() and self.app.guard.fd is not None):
            return True
        self.app_transfer = None
        self.note = 'Switch cancelled. Check power and readings before applying again.'
        self.app.win.present()
        return False
