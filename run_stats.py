"""One summary per controller-confirmed run. Never opens a device."""
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import time

from preferences import atomic_text

LIMIT = 50
CHANNELS = ('cpu', 'gpu', 'cr', 'gr')
KINDS = {'test': 'Trial', 'apply': 'Applied', 'boost': 'Boost'}


def valid(key, value):
    if type(value) is not int:
        return False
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

    def observe(self, sample):
        self.samples += 1
        for key in CHANNELS:
            value = sample.get(key)
            if valid(key, value):
                low, high = self.ranges.get(key, (value, value))
                self.ranges[key] = [min(low, value), max(high, value)]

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
                if self.path.stat().st_size > 131072:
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
