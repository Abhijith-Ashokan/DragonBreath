#!/usr/bin/python3 -I
"""DragonBreath helper entry point, session orchestration and JSON protocol."""
import contextlib
import json
import math
import os
from pathlib import Path
import select
import signal
import sys
import time

if __name__ == '__main__':
    # Isolated Python omits the script directory. Use only installed siblings.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from gl63_control.transitions import FanTransitions
from gl63_control import hardware, profiles, recovery
from gl63_control.hardware import (
    ADV, ALLOW, AUTO, BOOST, MODE, STATE, Board, Hardware, IntelTurbo, PackagePower, check_machine,
)
from gl63_control.policies import (
    FAST_TEMP, START_TEMP, STOP_TEMP, Calibration, CurveHolds, FanStopPolicy, QuietPolicy,
)
from gl63_control.profiles import (
    CAL_STEPS, CPU, CPU_T, FIXED_PRESETS, FW, GPU, GPU_T, QUIET_CPU, QUIET_IDLE,
    QUIET_TRIAL, STOP_TRIAL, calibration_curve, check, curves, quiet_curve, quiet_record,
)
from gl63_control.sensors import (
    SensorReader, agree, checked, fan_rpm, heat_warning, same_band, temperature_fault, turbo_label,
)


def clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class PresetTrials:
    """Only the live helper uses disk. No desktop data grants approval."""
    def __init__(self, directory=None):
        self.directory = directory
        self.passed = set()
        self.limited = set()
        if directory is not None:
            for name in (*FIXED_PRESETS, profiles.BALANCED.name):
                try:
                    data = self.path(name).read_bytes()
                    if data == self.receipt(name):
                        self.remember(name, False)
                    elif data == self.receipt(name, True):
                        self.remember(name, True)
                except OSError:
                    pass

    def path(self, name):
        return self.directory / ('trial-' + name.lower() + '.json')

    @staticmethod
    def receipt(name, limited=False):
        if limited:
            # Existing receipts remain valid exclusively for unchanged Turbo.
            return json.dumps([2, 'disable_turbo', json.loads(PresetTrials.receipt(name))]).encode()
        if name == profiles.BALANCED.name:
            profile = profiles.BALANCED
            # Earlier Balanced receipts did not account for heat on transition reads.
            return json.dumps([2, FW.decode(), CPU_T, GPU_T, name, profile.pair,
                               profile.policy, profile.trial_seconds]).encode()
        # Bump the format if the fixed trial requirements change.
        return json.dumps([1, FW.decode(), CPU_T, GPU_T, name, FIXED_PRESETS[name]]).encode()

    def invalidate(self, name):
        if type(name) is str and name in self.passed:
            self.passed.remove(name)
            self.limited.discard(name)
            if self.directory is not None:
                self.path(name).unlink(missing_ok=True)

    def matches(self, name, limited):
        return name in self.passed and (name in self.limited) == limited

    def remember(self, name, limited):
        self.passed.add(name)
        if limited:
            self.limited.add(name)
        else:
            self.limited.discard(name)

    def approve(self, name, limited=False):
        if self.directory is not None:
            path = self.path(name)
            temp = path.with_suffix('.tmp')
            with temp.open('wb') as f:
                f.write(self.receipt(name, limited))
                f.flush()
                os.fsync(f.fileno())
            temp.replace(path)
        self.remember(name, limited)


TRANSITION_ERRORS = frozenset({
    'CPU RPM unconfirmed before Quiet change.',
    'CPU RPM repeatedly contradicted.',
    'Telemetry changed before fan start.',
    'CPU fan no longer at rest. Retry at idle.',
    'Telemetry changed before fan stop.',
    'Quiet rotation or telemetry changed before the idle step.',
    'Fan mode changed externally.',
    'CPU curve changed externally.',
    'Quiet curve readback failed.',
})


def transition_event(error):
    """Use only known helper failures in history, never arbitrary exception text."""
    reason = str(error)
    if reason not in TRANSITION_ERRORS:
        reason = 'Quiet transition check failed.'
    return 'Restore after ' + reason


class TransitionFault(ValueError):
    """Keep the pre-restore evidence separate from the Automatic reply."""
    def __init__(self, message, sample):
        super().__init__(message)
        self.sample = sample


class Controller(FanTransitions):
    def __init__(self, io, now=clock, power=None, turbo=None, trials=None):
        self.trials = trials or PresetTrials()
        self.preset = None
        self.custom_trials = []
        self.sensors = SensorReader(io)
        self.board = Board(io)
        self.early_requested = self.early_active = False
        self.profile = profiles.CUSTOM
        self.turbo = turbo
        self.turbo_boot = None
        self.turbo_requested = False
        self.power = power
        self.io = io
        self.now = now
        self.active = None
        self.approved = self.approved_policy = None
        self.quiet = self.hold_policy = None
        self.holds = (0, 0)
        self.calibration = None
        self.changed = False
        self.notice = ''
        self.board.verify()
        self.pending = io.saved() is not None
        if self.pending:
            self.notice = 'Interrupted session. Use Restore original before testing.'

    def val(self, address):
        return self.board.val(address)

    def tables(self):
        return self.board.tables()

    def restore(self):
        data = self.io.saved()
        self.active = self.quiet = self.hold_policy = None
        self.pending = data is not None
        self.io.verify_gate()
        if self.early_active:
            check(data and data.get('kind') == hardware.MARGIN_KIND,
                  'Quiet return journal missing or replaced. Check cooling.')
        if not data:
            check(not self.changed, 'Lost recovery record. Check cooling.')
            self.notice = 'No DragonBreath changes to restore.'
            return
        recovery.restore_settings(self.board, data, self.turbo, self.trials,
                                  interrupted=not self.changed)
        self.turbo_boot = None
        self.turbo_requested = False
        self.early_requested = self.early_active = False
        self.changed = self.pending = False
        self.notice = 'Original settings restored and verified.'

    def clear_session_trials(self):
        self.approved = self.approved_policy = None
        self.custom_trials.clear()

    def prepare_calibration(self, record):
        # The synchronous journal save can outlast the initial idle reading.
        before = self.now()
        self.io.save(record)
        self.pending = True
        try:
            self.board.verify()
            self.io.verify_gate()
            check(self.tables() == (CPU, GPU), 'Curves changed before calibration.')
            fresh = self.sensors.readings()
            check(fresh['mode'] == AUTO and not fresh['boost'],
                  'Fan mode changed before calibration.')
            check(0 <= self.now()-before <= 3, 'Calibration start timed out.')
            check(10 <= fresh['cpu'] < 45 and 10 <= fresh['gpu'] < 45,
                  'Calibration requires both chips below 45 °C.')
        except Exception:
            # No controller or Turbo writes yet. Discard only our unused
            # journal, without attempting to undo external changes.
            self.io.save(None)
            self.pending = False
            raise

    def start(self, cmd):
        check(not self.active and not self.pending, 'Restore original first.')
        self.board.verify()
        sample = self.sensors.readings()
        check(self.tables() == (CPU, GPU) and sample['mode'] == AUTO and not sample['boost'],
              'Start in Automatic with original curves and Cooler Boost off.')
        check(10 <= sample['cpu'] < 70 and 10 <= sample['gpu'] < 65, 'Start while both chips are cool and reporting valid temperatures.')
        self.io.verify_gate()
        action = cmd['op']
        policy = cmd.get('policy', 'fixed')
        preset = cmd.get('preset')
        profile = profiles.definition(policy, preset)
        if profile in (profiles.BALANCED, profiles.CUSTOM_LIMITED):
            check(action in ('test', 'apply'), 'Invalid profile operation.')
        if preset is not None:
            check(action in ('test', 'apply'), 'Unknown fixed preset.')
        holds = profiles.hold_times(cmd.get('holds', (0, 0)))
        check('holds' not in cmd or (action in ('apply', 'test') and
              profile in (profiles.CUSTOM, profiles.CUSTOM_LIMITED)), 'Only custom curves support holds.')
        gpu_cal = action == 'calibrate' and cmd.get('fan') == 'gpu'
        disable = cmd.get('disable_turbo', False)
        check(type(disable) is bool and ('disable_turbo' not in cmd or
              (action in ('apply', 'test') and (profile.direct or preset is not None))),
              'Only a built-in fan profile can use this Turbo option.')
        early = cmd.get('return_43', False)
        check(type(early) is bool and ('return_43' not in cmd or
              (profile is profiles.QUIET and disable and action in ('test', 'apply'))),
              '43 °C return requires continuous Quiet and Disable Turbo Boost.')
        if early:
            self.board.verify_margins()
        else:
            check(self.val(hardware.FIRST_MARGIN) != hardware.EARLY_MARGIN,
                  'Unowned 7 °C margin. Resolve the interrupted trial first.')
        # A distinct policy binds custom trial approval to the Turbo choice.
        disable = disable or profile is profiles.CUSTOM_LIMITED
        if action == 'calibrate':
            check(set(cmd) == ({'op', 'fan'} if gpu_cal else {'op'}), 'Calibration uses the built-in sequence only.')
            check(sample['cpu'] < 45 and sample['gpu'] < 45, 'Calibration requires both chips below 45 °C.')
            seq = (profiles.gpu_calibration_curve(profiles.GPU_STEPS[0]) if gpu_cal
                   else calibration_curve(CAL_STEPS[0]))
        elif action == 'boost':
            check(policy == 'fixed', 'Boost cannot use Quiet.')
            seq = (CPU, GPU)
        else:
            seq = profiles.validate_pair(profile, cmd['cpu'], cmd['gpu'])
            if action == 'apply' and not profile.direct:
                # Never grant a changed curve permission based on a GUI label.
                tested = (self.trials.matches(preset, disable) if preset else
                          profiles.custom_key(seq, policy, holds) in self.custom_trials)
                check(tested, 'Test this exact profile first.')
            elif action == 'test':
                self.trials.invalidate(preset)
        quiet = QuietPolicy() if policy in ('quiet', 'balanced') else None
        effective = seq
        if policy == 'quiet-stop':
            if action == 'test':
                check(sample['cpu'] < START_TEMP and sample['gpu'] < 45,
                      'Test fan stop below 46 °C CPU and 45 °C GPU.')
            quiet = FanStopPolicy(action == 'test')
            # Begin with the original idle table. All later transitions have
            # both their old and new values recorded before the first write.
            effective = (CPU, GPU)
        elif quiet:
            effective = (quiet_curve(quiet.update(sample['cpu'], self.now())), GPU)
        self.turbo_boot = None
        if disable:
            enabled = self.turbo.enabled() if self.turbo else None
            check(enabled is not None, 'Intel Turbo Boost unavailable. Uncheck Disable Turbo Boost and retry.')
            if enabled:
                self.turbo_boot = self.turbo.boot_id()
        # Only a trial that passed the entry checks supersedes a
        # session approval. A refused command has changed no settings.
        if action == 'test':
            self.approved = self.approved_policy = None
            if profile in (profiles.CUSTOM, profiles.CUSTOM_LIMITED):
                key = profiles.custom_key(seq, policy, holds)
                if key in self.custom_trials:
                    self.custom_trials.remove(key)
        self.calibration = None
        if action == 'calibrate':
            record = (dict(kind='gpu-calibration', cpu=seq[0], gpu=seq[1], policy='fixed')
                      if gpu_cal else dict(kind=action, speed=CAL_STEPS[0]))
            self.prepare_calibration(record)
            self.clear_session_trials()
        else:
            fields = {'preset':preset} if preset else {}
            recovery.save_profile(self.io, self.turbo_boot, kind=action,
                                  cpu=effective[0], gpu=effective[1], policy=policy, **fields)
        self.changed = True
        self.pending = True
        try:
            if self.turbo_boot:
                self.turbo.set_enabled(False)
            self.turbo_requested = disable
            self.early_requested = early
            if action == 'boost':
                self.board.setbyte(BOOST, self.val(BOOST) | 128)
            else:
                self.board.program(effective)
                check(self.tables() == effective, 'Curve readback failed.')
                self.board.setbyte(MODE, ADV)
            self.sensors.corrected.clear()
            self.preset = preset
            self.active = action
            self.trial_hot = False
            self.trial_turbo_conflict = False
            self.seq = seq
            self.effective = effective
            self.quiet = quiet
            self.profile = profile
            self.policy = policy
            self.t0 = self.now()
            self.trial_last = self.t0
            self.holds = holds
            self.hold_policy = CurveHolds(seq, holds, self.t0) if any(holds) else None
            if action == 'calibrate':
                self.calibration = Calibration(self.t0, gpu_cal)
            self.last = [self.t0, self.t0]
            self.pending = False
            self.notice = ''
        except Exception:
            # Restoration resets changed before the error reaches serve().
            self.clear_session_trials()
            self.restore()
            raise

    def tick(self):
        sample = self.sensors.readings()
        action = self.active
        end_reason = None
        fault_sample = None
        if action and action != 'calibrate':
            sample['sensor_events'] = []
            self.sensors.recheck_temperatures(sample, sample['sensor_events'])
        if action != 'calibrate':
            self.sensors.diagnostics(sample, active=bool(action))
        now = self.now()
        elapsed = now-self.t0 if action else 0
        duration = self.profile.trial_seconds
        limit = {'test':duration, 'boost':60}.get(action)
        if action == 'calibrate':
            sample = self.calibration_tick(sample, now)
        elif action:
            cause = ''
            done = limit and elapsed >= limit
            if action == 'test' and (self.preset or self.hold_policy):
                if now-self.trial_last > 5:
                    cause = 'Preset validation interrupted.'
                self.trial_last = now
            if action == 'boost':
                if not sample['boost']:
                    cause = 'Boost switched off.'
            elif sample['mode'] != ADV or sample['boost']:
                cause = 'Fan mode changed externally.'
            elif self.tables() != self.effective:
                cause = 'Fan curve changed externally.'
            # Valid heat must not clear Boost or discard higher fan requests.
            # Normal time limits, invalid telemetry and control faults still win.
            verified, fan_fault = self.sensors.control_readings(sample)
            cause = temperature_fault(sample) or cause or fan_fault
            self.track_trial_heat(sample)
            if self.early_requested and not cause:
                try:
                    self.board.verify()
                    self.board.verify_margins(self.early_active)
                    check(self.turbo.enabled() is False, 'Quiet return requires Turbo Boost off.')
                    if done:
                        check(self.early_active, 'Trial ended before the 43 °C return could engage.')
                except ValueError as error:
                    cause = str(error)
            if not cause:
                for i, (key, temp, threshold) in enumerate((('cr', sample['cpu'], 50), ('gr', sample['gpu'], 55))):
                    expected = action == 'boost' or self.effective[i][0] or temp > threshold
                    if not expected or 400 <= verified[key] <= 12000:
                        self.last[i] = now
                    elif now-self.last[i] >= 8 or done:
                        cause = 'Expected fan speed missing or implausible.'
            if self.quiet and not cause:
                cause = self.quiet.observe(verified, now, elapsed)
                if done and not cause:
                    cause = self.quiet.trial_error(now)
            if cause or done:
                peak = self.quiet.start_peak if action == 'test' and self.policy == 'quiet-stop' else None
                if cause and self.profile is profiles.BALANCED:
                    cause = cause.replace('Quiet', 'Balanced')
                if cause and self.quiet:
                    sample['quiet_floor'] = self.quiet.floor
                tested_limit = self.turbo_requested
                if done and tested_limit and self.turbo.enabled() is not False:
                    self.trial_turbo_conflict = True
                self.restore()
                end_reason = 'controller_fault' if cause else 'completed'
                if cause:
                    fault_sample = sample
                    fault_sample['active'] = action
                    fault_sample['sensor_events'].append('Restore after ' + cause)
                    self.trials.invalidate(self.preset)
                    self.clear_session_trials()
                    self.notice = cause+' '+self.notice
                elif action == 'test' and self.trial_turbo_conflict:
                    self.clear_session_trials()
                    end_reason = 'controller_fault'
                    self.notice = 'Turbo Boost changed during the trial. Automatic restored. Retest before applying.'
                elif action == 'test' and self.trial_hot:
                    end_reason = 'temperature_limit'
                    self.notice = 'Trial reached high temperatures. Automatic restored. Retest at idle.'
                elif action == 'test':
                    if self.profile in (profiles.CUSTOM, profiles.CUSTOM_LIMITED):
                        self.custom_trials.append(profiles.custom_key(self.seq, self.policy, self.holds))
                        del self.custom_trials[:-40]
                    self.approved = self.seq
                    self.approved_policy = self.policy
                    self.notice = 'Trial complete. Automatic restored. Check the readings before applying.'
                    if self.preset:
                        try:
                            self.trials.approve(self.preset, tested_limit)
                        except OSError:
                            self.trials.remember(self.preset, tested_limit)
                            self.notice = 'Trial passed. Approval is valid only in this session. Automatic restored.'
                    if peak is not None:
                        self.notice = (f'Cycle verified · sampled startup peak {peak:,} RPM. '
                                     'Automatic restored. Apply only if the start sounded quiet.')
                sample = self.sensors.readings()
                if action == 'boost' and not cause:
                    self.sensors.diagnostics(sample, active=False)
            elif self.hold_policy:
                try:
                    self.adjust_holds(sample, now)
                    sample['held_minimum'] = [row[0] for row in self.effective]
                except Exception:
                    self.clear_session_trials()
                    self.restore()
                    raise
            elif self.quiet:
                previous_floor = self.quiet.floor
                try:
                    self.adjust_quiet(sample, now)
                    if self.early_requested and not self.early_active:
                        self.try_early_return(sample, now)
                except Exception as error:
                    self.clear_session_trials()
                    self.restore()
                    self.trials.invalidate(self.preset)
                    if isinstance(error, ValueError):
                        sample.update(active=action, quiet_floor=previous_floor)
                        sample['sensor_events'].append(transition_event(error))
                        raise TransitionFault(str(error), sample) from error
                    raise
        if self.calibration:
            sample['calibration'] = self.calibration.status(now, self.active == 'calibrate')
        if self.early_requested:
            sample['return_43'] = self.early_active
        if self.quiet:
            sample.update(quiet_floor=self.quiet.floor, quiet_reason=self.quiet.reason)
        sample['warning'] = heat_warning(sample) if self.active and not temperature_fault(sample) else ''
        if self.turbo:
            sample['turbo_enabled'] = self.turbo.enabled()
            if self.active and self.turbo_requested and sample['turbo_enabled'] is not False:
                # Never fight a power manager or drop cooling over a power setting.
                if self.active == 'test':
                    self.trial_turbo_conflict = True
                if self.turbo_boot and sample['turbo_enabled'] is True:
                    record = dict(self.io.saved())
                    record.pop('restore_turbo_boot', None)
                    self.io.save(record)
                    self.turbo_boot = None
                sample['warning'] = sample['warning'] or f'Turbo Boost changed or unavailable. {self.profile.name} fan control is still active.'
        if fault_sample:
            sample['fault_sample'] = fault_sample
        if end_reason:
            sample['end_reason'] = end_reason
        sample['validated'] = sorted(self.trials.passed)
        sample['limited_presets'] = sorted(self.trials.limited)
        sample['custom_trials'] = self.custom_trials.copy()
        sample.update(active=self.active or '', remaining=max(0, math.ceil(limit-elapsed)) if limit and self.active else 0,
                 pending=self.pending, notice=self.notice, approved=self.approved, approved_policy=self.approved_policy,
                 original=(not self.active and self.tables() == (CPU, GPU)
                           and self.val(hardware.FIRST_MARGIN) != hardware.EARLY_MARGIN))
        return sample

    def request(self, cmd, control):
        op = cmd['op']
        if op != 'read':
            check(control, 'Read-only session.')
            if op == 'restore':
                was_applied = self.active == 'apply' and self.changed
                self.restore()
                result = self.tick()
                result['restored_application'] = was_applied
                return result
            elif op in ('test', 'boost', 'apply', 'calibrate'):
                self.start(cmd)
            else:
                raise ValueError('Unknown command.')
        return self.tick()


def automatic_sample(c):
    sample = c.tick()
    check(not c.changed and not sample['active'] and not sample['pending']
          and sample['original'] and sample['mode'] == AUTO and not sample['boost'],
          'Automatic cooling could not be verified.')
    return sample


def park(c, control):
    check(control and c.active == 'apply' and c.changed, 'No applied session to resume.')
    custom = (not c.hold_policy and c.profile in (profiles.CUSTOM, profiles.CUSTOM_LIMITED)
              and profiles.custom_key(c.seq, c.profile.policy) in c.custom_trials)
    check(c.profile.direct or c.trials.matches(c.profile.name, c.turbo_requested) or custom,
          'Only eligible applied profiles can resume.')
    # Exact custom approvals survive only on this same authorized pipe.
    c.restore()
    return dict(automatic_sample(c), parked=True)


def wake(c):
    if isinstance(c.io, Hardware):
        check_machine()
    c.io.verify_gate()
    c.board.verify()
    check(c.io.saved() is None, 'Recovery required after wake.')
    sample = automatic_sample(c)
    check(10 <= sample['cpu'] < 70 and 10 <= sample['gpu'] < 65 and
          all(checked(sample[key])[0] is not None for key in ('cpu_periods', 'gpu_periods')),
          'Wake readings are not ready for control.')
    return dict(sample, awake=True)


def serve(c, control):
    # The GUI polls. Never hold a custom mode if its pipe closes or it stalls.
    os.set_blocking(1, False)
    last = clock()
    buf = b''
    parked_at = None
    try:
        while True:
            # Only a verified, restored session can wait across a suspend gap.
            timeout = 4 if parked_at is None else 30 - (time.monotonic() - parked_at)
            if timeout <= 0 or not select.select([0], [], [], timeout)[0]:
                return
            if parked_at is None and clock()-last > 5:
                return
            data = os.read(0, 1024)
            if not data:
                return
            buf += data
            check(len(buf) <= 2048, 'Too much input.')
            while b'\n' in buf:
                raw, buf = buf.split(b'\n', 1)
                now = clock()
                if parked_at is None:
                    check(now-last <= 5, 'GUI timed out.')
                try:
                    cmd = json.loads(raw)
                    if parked_at is not None:
                        elapsed = time.monotonic() - parked_at
                        check(cmd == {'op': 'wake'} and not buf and elapsed < 30
                              and now-last-elapsed >= 0.2, 'No matching suspend and wake.')
                        result = wake(c)
                        parked_at = None
                    elif cmd['op'] == 'park':
                        check(not buf, 'Commands queued during suspend.')
                        result = park(c, control)
                        parked_at = time.monotonic()
                        now = clock()
                    elif cmd['op'] == 'monitor':
                        # One-way privilege reduction. Only undo this session's changes.
                        if c.changed:
                            c.restore()
                        check(not c.pending, 'Resolve the interrupted session before hiding.')
                        control = False
                        c.clear_session_trials()
                        c.notice = ''
                        result = c.tick()
                        result['monitor_ready'] = True
                    else:
                        result = c.request(cmd, control)
                except (ValueError, TypeError, KeyError) as err:
                    if parked_at is not None:
                        raise
                    if c.changed:
                        c.clear_session_trials()
                        c.restore()
                    result = c.tick()
                    result['notice'] = str(err)
                    result['end_reason'] = 'controller_fault'
                    if isinstance(err, TransitionFault):
                        result['fault_sample'] = err.sample
                last = now
                if c.power is not None:
                    result['watts'] = c.power.read(c.now())
                msg = json.dumps(result).encode()+b'\n'
                check(os.write(1, msg) == len(msg), 'GUI unavailable.')
    finally:
        if c.changed:
            c.restore()

def main(arg):
    check(arg in ('monitor', 'control', 'restore'), 'Choose monitor, control or restore.')
    check(os.geteuid() == 0, 'Use the desktop launcher.')
    # Raise outside critical EC operations by setting a shutdown flag via stdin EOF.
    def stop(*unused):
        with contextlib.suppress(OSError):
            os.close(0)
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    c = Controller(Hardware(), power=PackagePower() if arg != 'restore' else None,
                 turbo=IntelTurbo(), trials=PresetTrials(STATE))
    if arg == 'restore':
        c.restore()
        print(c.notice)
    else:
        serve(c, arg == 'control')

if __name__ == '__main__':
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else '')
    except Exception as e:
        # The desktop reads stderr only at EOF. Never log into that pipe per poll.
        print(f'DragonBreath helper ({type(e).__name__}) · {e}', file=sys.stderr)
        sys.exit(1)
