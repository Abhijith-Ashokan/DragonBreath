"""Offline GL63 CPU fan simulator. Reads DragonBreath CSVs, never hardware."""
import argparse
import csv
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

FIELDS = ('started_local', 'run_kind', 'profile', 'sample', 'elapsed_ms',
          'ec_cpu_c', 'quiet_min_pct', 'ec_cpu_pct')
PROFILES = ('Balanced', 'Quiet · Continuous', 'Quiet · Fan stop')
MAX_GAP_MS = 1500


@dataclass(frozen=True)
class Reading:
    session: tuple
    sample: int
    ms: int
    temp: int
    floor: int
    output: int
    gpu: int | None = None

    @property
    def control_temp(self):
        # 16P6EMS1.104 CPU fan selector. Earlier extracts may lack GPU data.
        if self.gpu is not None and self.gpu > 55 and self.gpu > self.temp:
            return self.gpu
        return self.temp


def read_csv(stream):
    rows = csv.DictReader(stream, strict=True)
    missing = set(FIELDS).difference(rows.fieldnames or ())
    if missing:
        raise ValueError('missing columns: ' + ', '.join(sorted(missing)))
    for row in rows:
        try:
            session = tuple(row[k] for k in FIELDS[:3])
            if not all(session) or None in row:
                raise ValueError('invalid session or extra columns')
            gpu = int(row['ec_gpu_c']) if row.get('ec_gpu_c') else None
            if gpu is not None and not 0 <= gpu <= 127:
                raise ValueError('invalid GPU reading')
            point = Reading(session, *(int(row[k]) for k in FIELDS[3:]), gpu)
            if not (point.sample > 0 and point.ms >= 0 and 10 <= point.temp <= 110
                    and 0 <= point.floor <= 100 and 0 <= point.output <= 100):
                raise ValueError('out-of-range reading')
        except (ValueError, TypeError) as error:
            raise ValueError(f'line {rows.line_num}: {error}') from error
        yield point


def step(state, temp, up=50, down=40):
    """Return the next EC percentage in the two-state, 31% floor model."""
    if state not in (31, 40) or not 10 <= down < up <= 57:
        raise ValueError('expected 31/40 state and 10 <= down < up <= 57')
    if temp >= up:
        return 40
    if temp <= down:
        return 31
    return state


def adjacent(a, b, kind='apply'):
    return (a.session == b.session and a.session[1] == kind
            and a.session[2] in PROFILES and b.sample == a.sample + 1
            and 0 < b.ms - a.ms <= MAX_GAP_MS)


@dataclass
class Score:
    pairs: int = 0
    rises: int = 0
    drops: int = 0
    errors: int = 0
    rollout_errors: int = 0
    aligned_pairs: int = 0
    earlier_errors: int = 0
    aligned_errors: int = 0
    later_errors: int = 0
    skipped: int = 0
    zero_pairs: int = 0
    zero_changes: int = 0


def replay(points, up=50, down=40, report=None):
    """Compare one-step and recursive predictions, reseeding only at breaks."""
    score = Score()
    previous = earlier = state = None
    for current in points:
        before, a = earlier, previous
        earlier, previous = previous, current
        if a is None:
            continue
        valid = adjacent(a, current)
        if valid and a.floor == current.floor == 0:
            score.zero_pairs += 1
            score.zero_changes += int(a.output != current.output)
        # The floor is logged after the update, the EC output before it.
        # Filter only on information available at the source of the pair.
        if not valid or a.floor != 31 or a.output not in (31, 40) or a.temp > 57:
            score.skipped += 1
            state = None
            continue
        expected = step(a.output, a.temp, up, down)
        state = step(a.output if state is None else state, a.temp, up, down)
        actual = current.output
        score.pairs += 1
        score.rises += int((a.output, actual) == (31, 40))
        score.drops += int((a.output, actual) == (40, 31))
        score.errors += int(expected != actual)
        score.rollout_errors += int(state != actual)
        # Timing sensitivity on the same eligible pairs. The later reading
        # is a retrospective comparison only, never used for prediction.
        if before is not None and adjacent(before, a):
            score.aligned_pairs += 1
            score.earlier_errors += int(step(a.output, before.temp, up, down) != actual)
            score.aligned_errors += int(expected != actual)
            score.later_errors += int(step(a.output, current.temp, up, down) != actual)
        if report and (actual != a.output or actual != expected):
            report(f'  sample {a.sample}->{current.sample} at {a.ms / 1000:.3f}s: '
                   f'{a.temp} C, EC {a.output}->{actual}%, predicted {expected}%')
    return score


# Offline hypotheses only. The next stock threshold (71 C) is outside the data.
LEVELS = (0, 40, 47, 54)
FLOORS = (0, 31, 40, 47, 54)
RISE = (50, 57, 64)
# Inclusive returns from the stock image. See verify_fan_hysteresis.py.
RETURN = (40, 49, 56)


def validate_returns(returns):
    if len(returns) != 3 or not (10 <= returns[0] < returns[1] < returns[2]) or any(
            low >= high for low, high in zip(returns, RISE)):
        raise ValueError('expected three ordered returns below their rise thresholds')


def fan_step(output, temp, floor, returns=RETURN):
    """Predict next output from the last visible step and logged minimum."""
    if output not in FLOORS or floor not in FLOORS or not 10 <= temp < 71:
        raise ValueError('outside the observed step model')
    validate_returns(returns)
    level = LEVELS.index(0 if output == 31 else output)
    if level < len(RISE) and temp >= RISE[level]:
        level += 1
    elif level and temp <= returns[level-1]:
        level -= 1
    return max(floor, LEVELS[level])


@dataclass
class StepCounts:
    pairs: int = 0
    changes: int = 0
    change_errors: int = 0
    errors: int = 0
    recursive_errors: int = 0


@dataclass
class Boundary:
    drops: int = 0
    holds: int = 0
    hottest_drop: int | None = None
    coolest_hold: int | None = None

    def observe(self, a, b):
        if b.output < a.output:
            self.drops += 1
            self.hottest_drop = max(self.hottest_drop or a.control_temp, a.control_temp)
        elif b.output == a.output:
            self.holds += 1
            self.coolest_hold = min(self.coolest_hold or a.control_temp, a.control_temp)

    def compatible(self):
        if not self.drops or not self.holds:
            return 'insufficient evidence'
        if self.hottest_drop >= self.coolest_hold:
            return 'no consistent threshold'
        if self.hottest_drop == self.coolest_hold - 1:
            return f'{self.hottest_drop} C'
        return f'{self.hottest_drop}..{self.coolest_hold - 1} C'


class StepStudy:
    """Accumulate independent runs without carrying state between files."""

    def __init__(self, kind):
        self.kind = kind
        self.groups = {k: StepCounts() for k in ('steady', 'changed', 'start', 'pending')}
        self.boundaries = {v: Boundary() for v in LEVELS[1:]}
        self.transitions = Counter()
        self.skipped = 0

    def add(self, points, report=None, returns=RETURN):
        state = None
        before = a = None
        for b in points:
            if a is not None:
                if not (adjacent(a, b, self.kind) and a.floor in FLOORS
                        and a.output in FLOORS and a.control_temp < 71):
                    self.skipped += 1
                    state = None
                else:
                    expected = fan_step(a.output, a.control_temp, a.floor, returns)
                    state = fan_step(a.output if state is None else state,
                                     a.control_temp, a.floor, returns)
                    # Only stratification sees the target row's minimum.
                    if before is None or not adjacent(before, a, self.kind):
                        group = 'start'
                    elif before.floor == a.floor == b.floor:
                        group = 'pending' if a.output < a.floor else 'steady'
                    else:
                        group = 'changed'
                    counts = self.groups[group]
                    changed = a.output != b.output
                    miss = expected != b.output
                    counts.pairs += 1
                    counts.changes += changed
                    counts.errors += miss
                    counts.change_errors += changed and miss
                    counts.recursive_errors += state != b.output
                    if changed:
                        self.transitions[group, a.output, b.output] += 1
                    if (group == 'steady' and a.output in self.boundaries
                            and a.floor < a.output and b.output in FLOORS
                            and b.output >= a.floor):
                        self.boundaries[a.output].observe(a, b)
                    if report and (changed or miss or state != b.output):
                        report(f'  {a.sample}->{b.sample} {group} {a.control_temp} C, '
                               f'min {a.floor}%, EC {a.output}->{b.output}%, '
                               f'predicted {expected}%, recursive {state}%')
            before, a = a, b

    def summary(self):
        print(f'{self.kind}: {self.skipped} excluded pairs')
        for name, s in self.groups.items():
            print(f'  {name}: {s.pairs} pairs, {s.changes} changes, '
                  f'{s.change_errors} missed changes, {s.errors} total one-step errors, '
                  f'{s.recursive_errors} recursive errors')
            counts = [f'{a}->{b}: {n}' for (group, a, b), n in sorted(self.transitions.items())
                      if group == name]
            if counts:
                print('    ' + ', '.join(counts))
        for output, evidence in self.boundaries.items():
            print(f'  {output}% return: {evidence.compatible()} '
                  f'(drops: {evidence.drops}, holds above minimum: {evidence.holds})')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', type=Path, nargs='+')
    parser.add_argument('--events', action='store_true', help='show changes and one-step misses')
    parser.add_argument('--grid', action='store_true', help='compare nearby thresholds')
    parser.add_argument('--steps', action='store_true',
                        help='replay the extended model, separating applied runs and tests')
    parser.add_argument('--returns', type=int, nargs=3, metavar=('LOW', 'MID', 'HIGH'),
                        help='override the three return temperatures with --steps')
    args = parser.parse_args()
    if args.steps and args.grid:
        parser.error('--grid is for the original two-state replay only')
    if args.returns and not args.steps:
        parser.error('--returns requires --steps')
    returns = args.returns or RETURN
    try:
        validate_returns(returns)
    except ValueError as error:
        parser.error(str(error))
    studies = {}
    for path in args.logs:
        try:
            with path.open(encoding='utf-8-sig', newline='') as stream:
                points = list(read_csv(stream))
        except (OSError, ValueError, csv.Error) as error:
            parser.error(f'{path}: {error}')
        print(f'{path.name} ({len(points)} samples)')
        if args.steps:
            if (len({p.session for p in points}) != 1
                    or points[0].session[1] not in ('apply', 'test')):
                parser.error(f'{path}: supply one applied run or timed test per file')
            kind = points[0].session[1]
            if any(p.session[2] not in PROFILES for p in points):
                parser.error(f'{path}: expected a Quiet or Balanced profile')
            study = studies.setdefault(kind, StepStudy(kind))
            study.add(points, print if args.events else None, returns)
            continue
        s = replay(points, report=print if args.events else None)
        print(f'  31% floor: {s.pairs} pairs, {s.rises} rises, {s.drops} drops, '
              f'{s.skipped} excluded pairs')
        if s.zero_pairs:
            print(f'  Zero floor (unscored): {s.zero_pairs} pairs, {s.zero_changes} EC changes')
        if not s.pairs:
            print('  No eligible 31% data.')
            continue
        print(f'  50/40 errors: {s.errors} one-step, {s.rollout_errors} recursive')
        if args.grid:
            print(f'  Temperature alignment errors ({s.aligned_pairs} comparable pairs): '
                  f'earlier {s.earlier_errors}, current {s.aligned_errors}, later {s.later_errors}')
            print('  One-step errors by temperature (C)')
            print('  up/down     39     40     41')
            for up in (49, 50, 51):
                counts = [replay(points, up, down).errors for down in (39, 40, 41)]
                print(f'  {up:7}' + ''.join(f'{n:7}' for n in counts))

    if args.steps:
        print('Candidate returns (C):', *returns)
        for study in studies.values():
            study.summary()


if __name__ == '__main__':
    main()
