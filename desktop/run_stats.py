"""Local run history and optional Intel temperature readings. No EC access."""
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import os
import re
from pathlib import Path
import time
import uuid

from version import VERSION
from desktop.fan_insights import Calibrations, Settled
from gl63_control.sensors import checked
from desktop.preferences import atomic_output, atomic_text
from desktop.diagnostics import Diagnostics, Recording, RECENT

MAX_HISTORY_BYTES = 8 * 1024 * 1024

LIMIT = 50
TRACE_LIMIT = RECENT
TRACE_KEYS = ('cpu', 'intel', 'cr', 'gpu', 'gr', 'quiet_floor')
CHANNELS = ('cpu', 'gpu', 'cr', 'gr')
KINDS = {'test': 'Trial', 'apply': 'Applied', 'boost': 'Boost'}
END_LABELS = {
    'manual_restore':'Restored manually', 'profile_switch':'Profile switch',
    'sleep':'Sleep', 'quit':'Quit', 'window_closed':'Window closed',
    'completed':'Completed', 'temperature_limit':'Temperature limit',
    'controller_fault':'Controller fault', 'interrupted':'Connection lost',
}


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
class FanStats:
    """Full-run counters. Keep live sample state out of the saved summary."""
    stopped_ms: int = 0
    low_ms: int = 0
    high_ms: int = 0
    other_ms: int = 0
    above_low_ms: int = 0
    longest_ms: int = 0
    starts: int = 0
    early: int = 0
    hot: int = 0
    trial: int = 0
    peak: int = 0
    peak_sum: int = 0
    temperatures: dict = field(default_factory=dict)
    settled: Settled | None = None

    def __post_init__(self):
        self._previous = None
        self._high_run = 0
        self._start_at = None
        self._start_peak = 0

    @property
    def covered(self):
        return self.stopped_ms + self.low_ms + self.high_ms + self.other_ms

    def validate(self, samples, seconds):
        if self.settled is not None:
            if isinstance(self.settled, dict):
                self.settled = Settled(**self.settled)
            if not isinstance(self.settled, Settled):
                raise ValueError('Invalid speed data')
            self.settled.validate(samples)
        for key, value in vars(self).items():
            if key.startswith('_') or key in ('temperatures','settled'):
                continue
            if type(value) is not int or not 0 <= value <= max(samples*12000, (seconds+1)*1000):
                raise ValueError('Invalid fan statistic')
        valid_keys = {str(n) for n in range(10, 111)}
        if (not isinstance(self.temperatures, dict)
                or any(k not in valid_keys or type(v) is not int or v < 1
                       for k,v in self.temperatures.items())
                or sum(self.temperatures.values()) > samples
                or self.starts > samples or self.early+self.hot+self.trial > samples
                or self.peak_sum < self.peak or self.peak > 12000 or self.peak_sum > self.starts*12000
                or self.covered > (seconds+1)*1000
                or max(self.longest_ms,self.above_low_ms) > self.high_ms):
            raise ValueError('Invalid fan summary')

    def observe(self, sample, ms):
        if valid('cpu',sample.get('cpu')):
            key = str(sample['cpu'])
            self.temperatures[key] = self.temperatures.get(key,0) + 1
        reason = sample.get('quiet_start')
        if reason == 'early':
            self.early += 1
        elif reason == 'hot':
            self.hot += 1
        elif reason == 'trial':
            self.trial += 1

        # A request can coincide with a firmware start or an already moving fan.
        # Count observed starts only on valid zero-to-positive transitions.
        rpm = sample.get('cr')
        previous = self._previous
        if not valid('cr',rpm):
            self._previous = self._start_at = None
            self._high_run = 0
            return
        self._previous = (ms, rpm, sample.get('quiet_floor'))
        if previous is None or not 0 <= ms - previous[0] <= 3000:
            self._start_at = None
            self._high_run = 0
            return
        then, before, floor = previous
        delta = ms - then
        if before == 0:
            self.stopped_ms += delta
        elif 1600 <= before <= 2100:
            self.low_ms += delta
        elif before > 2200:
            self.high_ms += delta
            if floor in (0,31):
                self.above_low_ms += delta
            self._high_run += delta
            self.longest_ms = max(self.longest_ms, self._high_run)
        else:
            self.other_ms += delta
        if rpm <= 2200:
            self._high_run = 0

        if before == 0 and rpm:
            self.starts += 1
            self._start_at, self._start_peak = ms, 0
        if self._start_at is not None:
            if not rpm or ms - self._start_at > 5000:
                self._start_at = None
            elif rpm > self._start_peak:
                self.peak_sum += rpm - self._start_peak
                self._start_peak = rpm
                self.peak = max(self.peak, rpm)

    def share(self, ms):
        return f'{ms/self.covered:.1%}' if self.covered else '—'

    def summary(self):
        return (f'Fan starts  {self.starts}     ·     Stopped  {self.share(self.stopped_ms)}'
                f'     ·     Above 2,200 RPM  {self.share(self.high_ms)}')

    def temperature_summary(self):
        count = sum(self.temperatures.values())
        average = sum(int(k)*v for k,v in self.temperatures.items()) / count
        seen = 0
        for key in sorted(self.temperatures,key=int):
            seen += self.temperatures[key]
            if seen*100 >= count*95:
                return average, key

    def details(self, chip='CPU'):
        def span(ms):
            return f'{ms/1000:,.1f} s  ({self.share(ms)})'
        lines = [f'Observed time   {self.covered/1000:,.1f} s',
                 f'0 RPM   {span(self.stopped_ms)}',
                 f'1,600–2,100 RPM   {span(self.low_ms)}',
                 f'Above 2,200 RPM   {span(self.high_ms)}',
                 f'Other speeds   {span(self.other_ms)}',
                 f'Longest stretch above 2,200 RPM   {self.longest_ms/1000:,.1f} s']
        if self.above_low_ms:
            lines.append(f'Above 2,200 RPM with a 0% or 31% minimum   {self.above_low_ms/1000:,.1f} s')
        if self.early or self.hot or self.trial:
            lines.append(f'Quiet start requests   {self.early} at 46–50 °C   ·   {self.hot} above 50 °C'
                         + (f'   ·   {self.trial} trial' if self.trial else ''))
        if self.covered >= 60000:
            lines.append(f'Observed starts per hour   {self.starts*3600000/self.covered:.1f}')
        if self.starts:
            lines.append(f'Startup peaks over 5 s   {self.peak_sum/self.starts:,.0f} RPM average'
                         f'   ·   {self.peak:,} RPM highest')
        if self.temperatures:
            average, key = self.temperature_summary()
            lines.append(f'{chip} temperature   {average:.1f} °C average   ·   {key} °C at the 95th percentile')
        return '\n'.join(lines)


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
    fan: FanStats | None = None
    diagnostics: Diagnostics | None = None
    checked_fan: FanStats | None = None
    archive: str | None = None
    app_version: str | None = None
    end_reason: str | None = None
    gpu_fan: FanStats | None = None
    checked_gpu_fan: FanStats | None = None

    def __post_init__(self):
        # Runtime-only state, excluded from the history index.
        self._recording = None
        self._archive_path = None

    def partial_export(self):
        if self._recording is not None or self.archive:
            return False
        return self.samples > (len(self.diagnostics.rows()) if self.diagnostics else len(self.trace))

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
        if self.diagnostics:
            return self.diagnostics.table()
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
        if self.app_version is not None and (type(self.app_version) is not str
                or not re.fullmatch(r'[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}',self.app_version)):
            raise ValueError('Invalid app version')
        if self.end_reason is not None and self.end_reason not in END_LABELS:
            raise ValueError('Invalid end reason')
        datetime.fromisoformat(self.started)
        if self.archive is not None and (not isinstance(self.archive, str)
                or len(self.archive) != 32 or uuid.UUID(hex=self.archive).hex != self.archive
                or self.diagnostics is None):
            raise ValueError('Invalid recording ID')
        if self.fan is not None:
            if isinstance(self.fan, dict):
                self.fan = FanStats(**self.fan)
            if not isinstance(self.fan, FanStats):
                raise ValueError('Invalid fan statistics')
            self.fan.validate(self.samples, self.seconds)
        if self.diagnostics is not None or self.checked_fan is not None:
            if isinstance(self.diagnostics, dict):
                self.diagnostics = Diagnostics(**self.diagnostics)
            if isinstance(self.checked_fan, dict):
                self.checked_fan = FanStats(**self.checked_fan)
            if (not isinstance(self.diagnostics, Diagnostics)
                    or not isinstance(self.checked_fan, FanStats) or self.fan is None):
                raise ValueError('Incomplete diagnostic history')
            self.diagnostics.validate(self.samples, self.seconds)
            self.checked_fan.validate(self.samples, self.seconds)
        for key in ('gpu_fan', 'checked_gpu_fan'):
            stats = getattr(self, key)
            if stats is not None:
                if isinstance(stats, dict):
                    stats = FanStats(**stats)
                    setattr(self, key, stats)
                if not isinstance(stats, FanStats):
                    raise ValueError('Invalid GPU statistics')
                stats.validate(self.samples, self.seconds)
        if self.checked_gpu_fan and not (self.gpu_fan and self.diagnostics):
            raise ValueError('Incomplete GPU history')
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
        self.calibrations = Calibrations(self.path.with_name('calibrations.json'))
        self.folder = self.path.parent/'recordings'
        self.current = None
        self.completed = []
        self._expired = set()
        self.error = ''
        self.writable = True
        try:
            if self.path.exists():
                if self.path.stat().st_size > MAX_HISTORY_BYTES:
                    raise ValueError('Oversized history')
                rows = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(rows, list) or len(rows) > LIMIT:
                    raise ValueError('Invalid history')
                runs = [Run(**row) for row in rows]
                for run in runs:
                    run.validate()
                    if run.archive:
                        run._archive_path = self.folder/(run.archive+'.jsonl.gz')
                self.completed = runs
        except (OSError, ValueError, TypeError, RecursionError):
            self.writable = False
            self.error = 'Could not load run history. This session stays in memory.'

    def update(self, sample, profile):
        self.calibrations.update(sample)
        kind = sample.get('active')
        fault = sample.get('fault_sample')
        if not kind and fault and fault.get('active') in KINDS:
            # Record the failed poll in the old run, never the post-restore readings.
            self.update(fault, profile)
        if self.current and self.current.kind != kind:
            self.finish(reason=sample.get('end_reason') or ('profile_switch' if kind in KINDS else 'completed'))
        if kind not in KINDS:
            return
        if not self.current:
            self.start = time.monotonic()
            self.current = Run('Cooler Boost' if kind == 'boost' else profile,
                               kind, datetime.now().astimezone().isoformat(timespec='seconds'), app_version=VERSION)
        elapsed = time.monotonic() - self.start
        self.current.seconds = int(elapsed)
        if self.current.fan is None:
            self.current.fan = FanStats()
            self.current.gpu_fan = FanStats()
        ms = int(elapsed * 1000)
        self.current.fan.observe(sample, ms)
        self.current.gpu_fan.observe(dict(cpu=sample.get('gpu'), cr=sample.get('gr')), ms)
        self.current.observe(sample)
        if sample.get('cpu_periods') and sample.get('gpu_periods'):
            if self.current.diagnostics is None:
                self.current.diagnostics = Diagnostics()
                self.current._recording = Recording()
                self.current.checked_fan = FanStats(settled=Settled())
                self.current.checked_gpu_fan = FanStats(settled=Settled())
            speed = self.current.diagnostics.observe(sample, self.current.samples, ms)
            self.current.checked_fan.observe(dict(sample, cr=speed), ms)
            gpu_speed = checked(sample['gpu_periods'])[0]
            self.current.checked_gpu_fan.observe(dict(cpu=sample['gpu'], cr=gpu_speed), ms)
            if kind != 'boost':
                self.current.checked_fan.settled.observe(sample.get('cpu_pct'), speed, ms)
                self.current.checked_gpu_fan.settled.observe(sample.get('gpu_pct'), gpu_speed, ms)
            self.current._recording.append(self.current.diagnostics.recent[-1])

    def finish(self, interrupted=False, reason=None):
        if not self.current:
            return
        run, self.current = self.current, None
        run.interrupted = interrupted
        run.end_reason = reason if reason in END_LABELS else ('interrupted' if interrupted else 'completed')
        if not interrupted:
            run.seconds = int(time.monotonic() - self.start)
        self.completed.insert(0, run)
        self._expired.update(old._archive_path for old in self.completed[LIMIT:] if old.archive)
        del self.completed[LIMIT:]
        if run.samples <= RECENT:
            # The summary already contains all samples for short runs.
            run._recording = None
        # Commit only after the run, never on the one-second polling path.
        if self.writable:
            try:
                # Retry any earlier run retained in memory after a write failure.
                for entry in self.completed:
                    if entry._recording is None:
                        continue
                    key = uuid.uuid4().hex
                    path = self.folder/(key+'.jsonl.gz')
                    with atomic_output(path, binary=True) as output:
                        output.writelines(entry._recording.snapshot())
                    entry.archive = key
                    entry._archive_path = path
                    entry._recording = None
                data = json.dumps([asdict(r) for r in self.completed], separators=(',', ':'))+'\n'
                if len(data) > MAX_HISTORY_BYTES:
                    raise ValueError('Oversized history')
                atomic_text(self.path, data)
                self.error = ''
            except (OSError, ValueError):
                self.error = 'Could not save all run data. Export this session before quitting.'
                return
            # Only prune our own expired files once the new index has committed.
            kept = {r._archive_path for r in self.completed}
            for path in self._expired - kept:
                try:
                    path.unlink(missing_ok=True)
                    self._expired.remove(path)
                except OSError:
                    self.error = 'Could not remove an expired recording.'
