"""Read-only CPU power study for DragonBreath CSV exports. Python 3.10+."""
import argparse
import csv
from collections import defaultdict, deque
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from statistics import fmean, median

CONTEXT = ('run_kind', 'profile', 'power_source', 'power_profile', 'turbo_enabled')
REQUIRED = ('started_local', 'run_kind', 'profile', 'sample', 'elapsed_ms',
            'ec_cpu_c', 'quiet_min_pct', 'ec_cpu_pct', 'package_w')


def snapshot(root=Path('/sys/devices/system/cpu')):
    """Read only driver and policy settings. Group policies with identical values."""
    def value(path):
        try:
            return path.read_text(encoding='ascii').strip() or '?'
        except (OSError, UnicodeError):
            return '?'

    fields = ('status', 'no_turbo', 'min_perf_pct', 'max_perf_pct')
    yield 'intel_pstate: ' + ' '.join(
        f'{k}={value(root/"intel_pstate"/k)}' for k in fields)
    fields = ('scaling_driver', 'scaling_governor', 'energy_performance_preference',
              'energy_performance_available_preferences', 'scaling_min_freq', 'scaling_max_freq')
    groups = defaultdict(list)
    for policy in sorted((root/'cpufreq').glob('policy[0-9]*')):
        groups[tuple(value(policy/k) for k in fields)].append(policy.name)
    if not groups:
        yield 'No readable CPUFreq policies found.'
    for settings, names in groups.items():
        yield ', '.join(names)
        for name, setting in zip(fields, settings):
            unit = ' kHz' if name.endswith('_freq') and setting != '?' else ''
            yield f'  {name}: {setting}{unit}'


@dataclass(frozen=True)
class Sample:
    session: str
    context: tuple
    number: int
    ms: int
    temp: int
    floor: int
    ec: int
    watts: float | None
    mhz: int | None


def read_samples(stream):
    rows = csv.DictReader(stream, strict=True)
    missing = set(REQUIRED).difference(rows.fieldnames or ())
    if missing:
        raise ValueError('missing columns: ' + ', '.join(sorted(missing)))
    for row in rows:
        try:
            if None in row or any(row[k] is None for k in REQUIRED):
                raise ValueError('malformed row')
            w = float(row['package_w']) if row['package_w'] else None
            mhz = int(row['cpu_freq_mhz']) if row.get('cpu_freq_mhz') else None
            p = Sample(row['started_local'], tuple(row.get(k) or '?' for k in CONTEXT),
                       *(int(row[k]) for k in REQUIRED[3:8]), w, mhz)
            if (not p.session or not row['profile'] or not row['run_kind']
                    or p.number < 1 or p.ms < 0 or not 10 <= p.temp <= 110
                    or not 0 <= p.floor <= 100 or not 0 <= p.ec <= 100
                    or (w is not None and (not isfinite(w) or not 0 < w <= 250))
                    or (mhz is not None and not 0 < mhz <= 10000)):
                raise ValueError('invalid measurement')
        except (ValueError, TypeError) as error:
            raise ValueError(f'line {rows.line_num}: {error}') from error
        yield p


def segments(samples):
    """Break on discontinuities, settings changes and session boundaries."""
    part = []
    for b in samples:
        if part:
            a = part[-1]
            if (a.context != b.context or a.session != b.session
                    or b.number != a.number+1 or not 0 < b.ms-a.ms <= 1500):
                yield part
                part = []
        part.append(b)
    if part:
        yield part


def analyze(part, groups):
    # A watt reading averages a preceding interval. Never attribute the
    # first reading of a segment to a possibly new desktop power profile.
    window = deque(maxlen=30)
    best = None
    release = None
    for i, a in enumerate(part):
        if i and a.floor == 31 and a.ec == 40 and a.watts is not None:
            window.append(a.watts)
        else:
            window.clear()
        mean = fmean(window) if len(window) == 30 else None
        if mean is not None and (best is None or mean < best[0]):
            best = (mean, a.ms)
        if i == len(part)-1:
            continue
        b = part[i+1]
        if a.floor == 31 and a.ec == 40 and b.ec == 31 and release is None:
            release = (b.ms, a.temp, mean)
        if i and a.floor == a.ec == 31 and b.ec in (31, 40):
            groups[a.context, b.ec].append(a)
    return best, release


def show(values, fn=median):
    valid = [v for v in values if v is not None]
    return f'{fn(valid):.2f}' if valid else 'n/a'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', action='store_true', help='read local CPU policy settings')
    parser.add_argument('logs', type=Path, nargs='*')
    args = parser.parse_args()
    if not args.logs and not args.snapshot:
        parser.error('provide CSVs or --snapshot')
    if args.snapshot:
        print(*snapshot(), sep='\n')
    groups = defaultdict(list)
    for path in args.logs:
        try:
            with path.open(encoding='utf-8-sig', newline='') as stream:
                parts = list(segments(read_samples(stream)))
            if not parts:
                raise ValueError('no readings')
        except (OSError, ValueError, csv.Error) as error:
            parser.error(f'{path}: {error}')
        print(path.name)
        for part in parts:
            best, release = analyze(part, groups)
            print(f'  {part[0].ms/1000:.3f}–{part[-1].ms/1000:.3f}s, '
                  + ' / '.join(part[0].context))
            print(f'    {len(part)} readings, mean {show([p.watts for p in part[1:]], fmean)} W, '
                  f'EC {min(p.temp for p in part)}–{max(p.temp for p in part)} C, '
                  f'EC >=50 C: {sum(p.temp >= 50 for p in part)} samples, '
                  f'peak reported {show([p.mhz for p in part], max)} MHz')
            if part[-1].ms - part[0].ms >= 60000:
                first = [p for p in part[1:] if p.ms - part[0].ms < 60000]
                watts = [p.watts for p in first if p.watts is not None]
                print(f'    First minute: {show(watts, fmean)} W (n={len(watts)}), '
                      f'peak {show([p.mhz for p in first], max)} MHz')
            if best:
                print(f'    Lowest 30-reading mean at 40% with 31% minimum: '
                      f'{best[0]:.3f} W ending at {best[1]/1000:.3f}s')
            if release:
                ms, temp, watts = release
                power = 'n/a' if watts is None else f'{watts:.3f} W'
                print(f'    First 40->31% at {ms/1000:.3f}s after {temp} C, '
                      f'preceding 30 readings: {power}')
    for (context, output), rows in sorted(groups.items()):
        watts = [p.watts for p in rows if p.watts is not None]
        mhz = [p.mhz for p in rows if p.mhz is not None]
        print(' / '.join(context), f'31->{output}%: {len(rows)} pairs, '
              f'median {show(watts)} W (n={len(watts)}), '
              f'median {show(mhz)} MHz (n={len(mhz)}), '
              f'EC >=50 C: {sum(p.temp >= 50 for p in rows)}')


if __name__ == '__main__':
    main()
