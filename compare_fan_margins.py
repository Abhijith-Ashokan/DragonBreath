"""Replay low-step CPU fan requests under alternative margins. CSV data only."""
import argparse
import csv
from collections import Counter
from pathlib import Path

from replay_hysteresis import PROFILES, adjacent, read_csv, step

MARGINS = (10, 9, 8, 7, 6, 5, 4)


def compare(points):
    """Reseed from recorded output only when a new eligible segment begins."""
    stats = {width: Counter() for width in MARGINS}
    states = {}
    for a, b in zip(points, points[1:]):
        if not (adjacent(a, b) and a.floor == b.floor == 31
                and a.output in (31, 40) and a.gpu is not None and a.control_temp < 57):
            states.clear()
            continue
        for width, row in stats.items():
            previous = states.get(width, a.output)
            current = step(previous, a.control_temp, down=50-width)
            row['pairs'] += 1
            row['quiet'] += current == 31
            row['rises'] += current > previous
            row['drops'] += current < previous
            row['different'] += current != b.output
            states[width] = current
    return stats


def summarize(paths):
    seen = set()
    totals = {width: Counter() for width in MARGINS}
    for path in paths:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            points = list(read_csv(stream))
        if len(points) < 2 or len({p.session for p in points}) != 1:
            raise ValueError('expected a single recording of at least two samples')
        key, kind, profile = points[0].session
        if kind != 'apply' or profile not in PROFILES:
            raise ValueError('expected an applied Quiet or Balanced session')
        if key in seen:
            raise ValueError('duplicate session start, use only the final export')
        seen.add(key)
        for width, row in compare(points).items():
            totals[width].update(row)
    return totals


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('captures', type=Path, nargs='+')
    args = parser.parse_args()
    try:
        results = summarize(args.captures)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print('Fixed recorded temperatures and minimums. No airflow feedback.')
    print('margin return pairs rises drops quiet_samples')
    for width, row in results.items():
        print(width, 50-width, row['pairs'], row['rises'], row['drops'], row['quiet'])
    print('Stock mismatches:', results[10]['different'])
