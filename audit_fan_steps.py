"""Offline test of whether a Quiet minimum can hide a lower thermal step."""
import argparse
import csv
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from replay_hysteresis import FLOORS, LEVELS, PROFILES, adjacent, fan_step, read_csv


def candidates(previous, source):
    """Map possible next thermal steps to outputs before seeing the target.

    A new segment has no previous minimum. The visible output can be a
    software floor, so every stock step at or below it is possible.
    """
    if not previous:
        previous = {level for level in LEVELS if level <= source.output}
    advanced = {fan_step(level, source.control_temp, 0) for level in previous}
    return {level: max(level, source.floor) for level in advanced}


@dataclass
class Audit:
    counts: Counter = field(default_factory=Counter)
    releases: Counter = field(default_factory=Counter)
    longest_ms: int = 0

    def add(self, rows, report=None):
        """Run the two hypotheses in parallel. Never carry state across files."""
        previous = set()
        span = 0
        prior_floor = None
        cooled = False
        for a, b in zip(rows, rows[1:]):
            if (a.session[1] not in ('apply', 'test') or not adjacent(a, b, a.session[1])
                    or a.output not in FLOORS or a.floor not in FLOORS or a.control_temp >= 71):
                self.counts['skipped'] += 1
                previous = set()
                span = 0
                prior_floor = None
                cooled = False
                continue

            visible = fan_step(a.output, a.control_temp, a.floor)
            options = candidates(previous, a)
            predictions = set(options.values())
            outcome = ('miss' if b.output not in predictions else
                       'unique' if len(predictions) == 1 else 'ambiguous')
            self.counts[outcome] += 1
            self.counts['visible_errors'] += int(visible != b.output)
            # Describe observed history separately from the model's guesses.
            if a.control_temp <= 40:
                cooled = True
            elif a.control_temp >= 50:
                cooled = False
            release = prior_floor == 40 and a.floor == 31 and a.output == 40
            if release:
                self.releases[cooled, b.output] += 1

            # Count only uninterrupted intervals with a lower minimum and
            # measured 40% at both ends. No assumption about unseen RPM.
            if (a.output == b.output == 40 and a.floor == b.floor
                    and a.floor in (0, 31) and 41 <= a.control_temp <= 49 and 41 <= b.control_temp <= 49):
                span += b.ms - a.ms
                self.longest_ms = max(self.longest_ms, span)
            else:
                span = 0

            if report and (release or outcome != 'unique' or visible != b.output):
                report(f'  {a.sample}->{b.sample} {a.control_temp} C, minimum {a.floor}%, '
                       f'visible model {visible}, hidden model {sorted(predictions)}, '
                       f'observed {b.output} ({outcome})')

            # Condition only after scoring. An empty set forces a new seed.
            previous = {level for level, speed in options.items() if speed == b.output}
            prior_floor = a.floor

    def describe(self):
        c = self.counts
        return (f"{c['unique']} unique matches, {c['ambiguous']} ambiguous matches, "
                f"{c['miss']} misses, {c['skipped']} excluded, "
                f"{c['visible_errors']} visible-model errors. "
                f"Longest 40% hold with lower minimum in 41–49 C: "
                f"{self.longest_ms / 1000:.3f} s")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', nargs='+', type=Path)
    parser.add_argument('--events', action='store_true', help='show minimum releases, misses and ambiguities')
    args = parser.parse_args()
    totals = {}
    for path in args.logs:
        try:
            with path.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(read_csv(stream))
        except (OSError, ValueError, csv.Error) as error:
            parser.error(f'{path}: {error}')
        if (len(rows) < 2 or len({p.session for p in rows}) != 1
                or rows[0].session[1] not in ('apply', 'test')
                or rows[0].session[2] not in PROFILES):
            parser.error(f'{path}: expected one Quiet or Balanced run with at least two readings')
        kind = rows[0].session[1]
        print(path.name, kind)
        audit = Audit()
        audit.add(rows, print if args.events else None)
        print(' ', audit.describe())
        total = totals.setdefault(kind, Audit())
        total.counts.update(audit.counts)
        total.releases.update(audit.releases)
        total.longest_ms = max(total.longest_ms, audit.longest_ms)
    for kind, total in sorted(totals.items()):
        print(kind, total.describe())
        for (cooled, output), count in sorted(total.releases.items()):
            history = 'reached <=40 C' if cooled else 'no observed <=40 C'
            print(f'  Minimum 40->31%, {history}, next output {output}%: {count}')


if __name__ == '__main__':
    main()
