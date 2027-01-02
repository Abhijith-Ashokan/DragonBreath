"""Offline GL63 low-step simulator. Reads DragonBreath CSVs, never hardware."""
import argparse
import csv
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
            point = Reading(session, *(int(row[k]) for k in FIELDS[3:]))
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


def adjacent(a, b):
    return (a.session == b.session and a.session[1] == 'apply'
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', type=Path, nargs='+')
    parser.add_argument('--events', action='store_true', help='show changes and one-step misses')
    parser.add_argument('--grid', action='store_true', help='compare nearby thresholds')
    args = parser.parse_args()
    for path in args.logs:
        try:
            with path.open(encoding='utf-8-sig', newline='') as stream:
                points = list(read_csv(stream))
        except (OSError, ValueError, csv.Error) as error:
            parser.error(f'{path}: {error}')
        print(f'{path.name} ({len(points)} samples)')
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


if __name__ == '__main__':
    main()
