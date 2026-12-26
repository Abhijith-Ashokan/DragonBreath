"""Trusted GL63 profile data and validation, shared with the desktop editor."""
from dataclasses import dataclass
from types import MappingProxyType

FW = b"16P6EMS1.104"
CPU_T, GPU_T = (50, 57, 64, 71, 78, 85), (55, 60, 65, 70, 75, 80)
CPU, GPU = (0, 40, 47, 54, 61, 68, 75), (0, 53, 59, 65, 71, 77, 83)
QUIET_TRIAL = 90
QUIET_IDLE = 31
QUIET_CPU = (QUIET_IDLE,) + CPU[1:]
STOP_TRIAL = 120
# Calibration alone may step below the Quiet idle request.
# A successful run measures sustained rotation, never cold-start ability.
GPU_STEPS = GPU[1:4]
CAL_STEPS = (40, 37, 34, 31, 28, 25)


def check(condition, msg):
    if not condition:
        raise ValueError(msg)


@dataclass(frozen=True)
class Profile:
    name: str
    policy: str
    trial_seconds: int
    pair: tuple[tuple[int, ...], tuple[int, ...]] | None = None

    @property
    def trial_label(self):
        seconds = self.trial_seconds
        return f'Test {seconds // 60} min' if seconds % 60 == 0 else f'Test {seconds} s'

    @property
    def direct(self):
        return self.policy in ('quiet', 'quiet-stop')


QUIET = Profile('Quiet', 'quiet', QUIET_TRIAL, (QUIET_CPU, GPU))
FAN_STOP = Profile('Quiet', 'quiet-stop', STOP_TRIAL, QUIET.pair)
BALANCED = Profile('Balanced', 'balanced', QUIET_TRIAL, QUIET.pair)
CUSTOM = Profile('Custom', 'fixed', 30)
CUSTOM_LIMITED = Profile('Custom', 'custom-no-turbo', CUSTOM.trial_seconds)
STEADY = Profile('Steady', 'fixed', CUSTOM.trial_seconds, ((40,) + CPU[1:], GPU))
PERFORMANCE = Profile('Performance', 'fixed', CUSTOM.trial_seconds,
                      ((42, 49, 56, 65, 75, 86, 100), (53, 57, 65, 72, 80, 90, 100)))
BUILTINS = MappingProxyType({p.name: p for p in (FAN_STOP, BALANCED, STEADY, PERFORMANCE)})
FIXED_PRESETS = {p.name: p.pair for p in BUILTINS.values() if p.policy == 'fixed'}


def definition(policy, preset=None):
    """Resolve only recognised policy and preset combinations in the helper."""
    if policy == BALANCED.policy:
        check(preset == BALANCED.name, 'Balanced requires its built-in preset.')
        return BALANCED
    if preset is not None:
        check(policy == 'fixed' and type(preset) is str and preset in FIXED_PRESETS,
              'Unknown fixed preset.')
        return BUILTINS[preset]
    for profile in (FAN_STOP, QUIET, CUSTOM, CUSTOM_LIMITED):
        if policy == profile.policy:
            return profile
    raise ValueError('Unknown profile policy.')


def editor_profiles():
    return {name: [list(row) for row in profile.pair] for name, profile in BUILTINS.items()}


def curves(cpu, gpu):
    for seq, floor in ((cpu, CPU), (gpu, GPU)):
        check(type(seq) in (tuple, list) and len(seq) == 7, 'Seven points required.')
        check(all(type(a) is int and b <= a <= 100 for a, b in zip(seq, floor)),
              'Keep every point at or above the stored profile and at most 100%.')
        check(seq[0] == 0 or seq[0] >= floor[1], 'Idle must be off or at least the first running step.')
        check(list(seq) == sorted(seq), 'Fan speeds must rise or stay level.')
    return tuple(cpu), tuple(gpu)


def quiet_curve(floor):
    """Only raise lower steps. Higher cooling requests remain available in firmware."""
    return tuple(max(v, floor) for v in CPU)


def quiet_record(row):
    """Accept exact Quiet overlays, including legacy zero-idle recovery records."""
    check(type(row) in (tuple, list) and len(row) == len(CPU)
          and all(type(value) is int for value in row)
          and row[0] in (*CPU, QUIET_IDLE) and tuple(row) == quiet_curve(row[0]),
          'Unknown Quiet recovery table.')
    return tuple(row)


def calibration_curve(speed):
    check(type(speed) is int and speed in CAL_STEPS, 'Invalid calibration step.')
    return ((speed,)+CPU[1:], GPU)


def gpu_calibration_curve(speed):
    check(type(speed) is int and speed in GPU_STEPS, 'Invalid GPU calibration step.')
    return CPU, tuple(max(speed, point) for point in GPU)


def hold_times(values):
    check(type(values) in (tuple, list) and len(values) == 2 and
          all(type(v) is int and v in (0, 15, 30) for v in values), 'Invalid custom cooldown.')
    return tuple(values)


def custom_key(pair, policy, holds=(0, 0)):
    """Compact, lossless key for the two validated curves and their Turbo choice."""
    suffix = hold_times(holds) if any(holds) else ()
    return bytes([int(policy == CUSTOM_LIMITED.policy), *pair[0], *pair[1], *suffix]).hex()


def validate_pair(profile, cpu, gpu):
    if profile.direct or profile is BALANCED:
        check(quiet_record(cpu) == QUIET_CPU and curves(CPU, gpu)[1] == GPU,
              f'{profile.name} requires its built-in CPU and GPU settings.')
        return profile.pair
    pair = curves(cpu, gpu)
    if profile.pair is not None:
        check(pair == profile.pair, 'Preset curves do not match.')
    return pair
