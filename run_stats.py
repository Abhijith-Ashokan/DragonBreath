"""Local run history and optional Intel temperature readings. No EC access."""
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import time

from preferences import atomic_text

LIMIT = 50
TRACE_LIMIT = 180
TRACE_KEYS = ('cpu', 'intel', 'cr', 'gpu', 'gr', 'quiet_floor')
CHANNELS = ('cpu', 'gpu', 'cr', 'gr')
KINDS = {'test': 'Trial', 'apply': 'Applied', 'boost': 'Boost'}


class IntelPackage:
    """Optional Linux coretemp comparison. Never used to control either fan."""
    def __init__(self, base='/sys/class/hwmon'):
        self.base = Path(base)
        self.source = None
        self.retry_after = 0

    def discover(self):
        for hwmon in self.base.glob('hwmon*'):
            try:
                if (hwmon/'name').read_text().strip() != 'coretemp':
                    continue
                for label in hwmon.glob('temp*_label'):
                    if label.read_text().strip() == 'Package id 0':
                        return label.with_name(label.name.replace('_label', '_input'))
            except (OSError, ValueError):
                continue
        return None

    def read(self):
        try:
            if self.source is None:
                if time.monotonic() < self.retry_after:
                    return None
                self.retry_after = time.monotonic() + 30
                self.source = self.discover()
                if self.source is None:
                    return None
            milli = int(self.source.read_text().strip())
            if 0 <= milli <= 110000:
                return round(milli / 1000)
        except (OSError, ValueError):
            self.source = None
        return None


def valid(key, value):
    if type(value) is not int:
        return False
    if key == 'quiet_floor':
        return 0 <= value <= 100
    if key == 'intel':
        return 0 <= value <= 110
    if key in ('cpu', 'gpu'):
        return 10 <= value <= 110
    return value == 0 or 400 <= value <= 12000


@dataclass
class Run:
    profile: str
    kind: str
    started: str
    seconds: int = 0
    samples: int = 0
    ranges: dict = field(default_factory=dict)
    interrupted: bool = False
    trace: list = field(default_factory=list)

    def observe(self, sample):
        self.samples += 1
        self.trace.append([self.seconds] + [sample[key] if valid(key, sample.get(key)) else None
                                            for key in TRACE_KEYS])
        del self.trace[:-TRACE_LIMIT]
        for key in CHANNELS:
            value = sample.get(key)
            if valid(key, value):
                low, high = self.ranges.get(key, (value, value))
                self.ranges[key] = [min(low, value), max(high, value)]

    def trace_text(self):
        lines = []
        for elapsed, *values in reversed(self.trace):
            cells = ['—' if v is None else str(v) for v in values]
            lines.append(f'{elapsed:>6} {cells[0]:>5} {cells[1]:>6} {cells[2]:>7} '
                         f'{cells[3]:>6} {cells[4]:>7} {cells[5]:>6}')
        return '\n'.join(lines)

    def span(self, key):
        if key not in self.ranges:
            return '—'
        low, high = self.ranges[key]
        return f'{low:,}–{high:,}'

    def summary(self, index):
        chip, fan = (('cpu', 'cr'), ('gpu', 'gr'))[index]
        return f'{self.span(chip)} °C    ·    {self.span(fan)} RPM'

    def heading(self):
        minutes, seconds = divmod(self.seconds, 60)
        duration = f'{minutes}m {seconds:02d}s' if minutes else f'{seconds}s'
        state = 'Interrupted' if self.interrupted else KINDS[self.kind]
        return f'{self.profile}  ·  {state}  ·  {duration}'

    def validate(self):
        if not (isinstance(self.profile, str) and self.profile.isprintable()
                and 0 < len(self.profile) <= 64 and self.kind in KINDS
                and type(self.samples) is int and self.samples > 0
                and type(self.seconds) is int and self.seconds >= 0
                and type(self.interrupted) is bool and isinstance(self.ranges, dict)):
            raise ValueError('Invalid run')
        datetime.fromisoformat(self.started)
        if not isinstance(self.trace, list) or len(self.trace) > TRACE_LIMIT:
            raise ValueError('Invalid history length')
        for row in self.trace:
            if (not isinstance(row, list) or len(row) != 1 + len(TRACE_KEYS)
                    or type(row[0]) is not int or not 0 <= row[0] <= self.seconds
                    or any(v is not None and not valid(k, v) for k, v in zip(TRACE_KEYS, row[1:]))):
                raise ValueError('Invalid sensor history')
        for key, pair in self.ranges.items():
            low, high = pair
            if key not in CHANNELS or not valid(key, low) or not valid(key, high) or low > high:
                raise ValueError('Invalid range')


class RunHistory:
    def __init__(self, base=None):
        state = Path(base or os.getenv('XDG_STATE_HOME') or Path.home()/'.local/state')
        self.path = state/'dragonbreath'/'runs.json'
        self.current = None
        self.completed = []
        self.error = ''
        self.writable = True
        try:
            if self.path.exists():
                if self.path.stat().st_size > 1048576:
                    raise ValueError('Oversized history')
                rows = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(rows, list) or len(rows) > LIMIT:
                    raise ValueError('Invalid history')
                runs = [Run(**row) for row in rows]
                for run in runs:
                    run.validate()
                self.completed = runs
        except (OSError, ValueError, TypeError, RecursionError):
            self.writable = False
            self.error = 'Could not load run history. This session stays in memory.'

    def update(self, sample, profile):
        kind = sample.get('active')
        if self.current and self.current.kind != kind:
            self.finish()
        if kind not in KINDS:
            return
        if not self.current:
            self.start = time.monotonic()
            self.current = Run('Cooler Boost' if kind == 'boost' else profile,
                               kind, datetime.now().astimezone().isoformat(timespec='seconds'))
        self.current.seconds = int(time.monotonic() - self.start)
        self.current.observe(sample)

    def finish(self, interrupted=False):
        if not self.current:
            return
        run, self.current = self.current, None
        run.interrupted = interrupted
        if not interrupted:
            run.seconds = int(time.monotonic() - self.start)
        self.completed.insert(0, run)
        del self.completed[LIMIT:]
        # Commit only after the run, never on the one-second polling path.
        if self.writable:
            try:
                atomic_text(self.path, json.dumps([asdict(r) for r in self.completed])+'\n')
                self.error = ''
            except (OSError, ValueError):
                self.error = 'Could not save run history. New results remain in memory.'
