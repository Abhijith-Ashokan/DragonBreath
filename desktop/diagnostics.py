"""Diagnostic-only analysis and export. No hardware access or control decisions."""
import copy
import csv
from dataclasses import dataclass, field
import gzip
import io
import json
import re
import zlib
from typing import NamedTuple

from gl63_control.sensors import checked, fan_rpm, turbo_label

POWER_SOURCES = ('AC', 'Battery')
POWER_PROFILES = ('power-saver', 'balanced', 'performance')
POWER_COLUMNS = ['power_source', 'power_profile', 'turbo_enabled', 'cpu_freq_mhz']

WINDOW = 5
MAX_EVENTS = 12
RECENT = 180
REQUESTS = ('early', 'hot', 'trial')
EVENTS = ('CPU start', 'Possible firmware start', 'GPU start', 'CPU recheck',
          'GPU recheck', 'Possible firmware ramp', 'CPU high startup', 'GPU high startup')


def valid_event(tag):
    # Only the helper's bounded, printable evidence can supplement legacy tags.
    return (type(tag) is str and (tag in EVENTS or
            re.fullmatch(r'(?:CPU|GPU) temperature recheck [0-9]{1,3}(?:/[0-9]{1,3}){0,2}'
                         r'|CPU transition periods [0-9]{1,5}(?:/[0-9]{1,5}){0,2}'
                         r'|Restore after [A-Za-z0-9 .%°·,–-]{1,128}', tag)))


class Row(NamedTuple):
    number: int
    ms: int
    cpu: int
    intel: int | None
    gpu: int
    watts: float | None
    minimum: int | None
    cpu_pct: int | None
    gpu_pct: int | None
    cpu_periods: list
    gpu_periods: list
    request: str | None
    events: list
    # Defaults also decode pre-0.4.13 JSON history and compressed 13-field rows.
    power_source: str | None = None
    power_profile: str | None = None
    turbo_enabled: bool | None = None
    cpu_freq_mhz: int | None = None

    def validate(self, samples, seconds):
        def integer(v, limit):
            return type(v) is int and 0 <= v <= limit
        if not (integer(self.number, samples) and self.number > 0
                and integer(self.ms, (seconds+1)*1000)
                and integer(self.cpu, 255) and integer(self.gpu, 255)
                and (self.intel is None or integer(self.intel, 110))
                and all(v is None or integer(v, 100)
                        for v in (self.minimum, self.cpu_pct, self.gpu_pct))
                and (self.watts is None or (type(self.watts) in (float,int)
                                            and 0 <= self.watts <= 250))
                and all(type(p) is list and 1 <= len(p) <= 3 and
                        all(integer(t, 65535) for t in p)
                        for p in (self.cpu_periods, self.gpu_periods))
                and self.power_source in (*POWER_SOURCES, None)
                and self.power_profile in (*POWER_PROFILES, None)
                and (self.turbo_enabled is None or type(self.turbo_enabled) is bool)
                and (self.cpu_freq_mhz is None or (integer(self.cpu_freq_mhz, 10000) and self.cpu_freq_mhz > 0))
                and self.request in (*REQUESTS, None)
                and type(self.events) is list and len(self.events) <= len(EVENTS) + 6
                and all(valid_event(tag) for tag in self.events)):
            raise ValueError('Invalid diagnostic reading')

    def csv_fields(self):
        values = [self.number, self.ms, self.cpu, self.intel, self.gpu, self.watts,
                  self.minimum, self.cpu_pct, self.gpu_pct, self.request,
                  ' | '.join(self.events)]
        for periods in (self.cpu_periods, self.gpu_periods):
            values.extend([fan_rpm(periods[0]), *checked(periods), *periods,
                           *([None]*(3-len(periods)))])
        allowed = None if self.turbo_enabled is None else int(self.turbo_enabled)
        return values + [self.power_source, self.power_profile, allowed, self.cpu_freq_mhz]

    def power_text(self):
        turbo = turbo_label(self.turbo_enabled) if self.turbo_enabled is not None else None
        freq = f'{self.cpu_freq_mhz:,} MHz' if self.cpu_freq_mhz else None
        return ' · '.join(v for v in (self.power_source, self.power_profile, turbo, freq) if v)


def display(value):
    return '—' if value is None else str(value)


@dataclass
class Diagnostics:
    recent: list = field(default_factory=list)
    windows: list = field(default_factory=list)
    verified_peaks: list = field(default_factory=lambda: [None, None])
    disagreements: list = field(default_factory=lambda: [0, 0])
    missing: list = field(default_factory=lambda: [0, 0])
    possible: int = 0
    ramps: int = 0

    def __post_init__(self):
        self._start = [None, None]
        self._ends = []
        self._base = self._rise = None
        self._tagged = False

    def validate(self, samples, seconds):
        for counts, limit in ((self.disagreements,samples), (self.missing,samples),
                              (self.verified_peaks,12000)):
            if (not isinstance(counts,list) or len(counts)!=2 or
                    any(not (counts is self.verified_peaks and n is None) and
                        (type(n) is not int or not 0 <= n <= limit) for n in counts)):
                raise ValueError('Invalid diagnostic totals')
        if (type(self.possible) is not int or not 0 <= self.possible <= samples
                or type(self.ramps) is not int or not 0 <= self.ramps <= samples
                or not isinstance(self.windows,list) or len(self.windows)>MAX_EVENTS):
            raise ValueError('Invalid event history')
        for rows, limit in [(self.recent, RECENT)] + [(w, 2*WINDOW+1) for w in self.windows]:
            if not isinstance(rows,list) or not 1 <= len(rows) <= limit:
                raise ValueError('Invalid diagnostic window')
            previous = 0
            for i, fields in enumerate(rows):
                if not isinstance(fields,(list,Row)):
                    raise ValueError('Invalid diagnostic row')
                row = Row(*fields)
                row.validate(samples,seconds)
                if row.number <= previous:
                    raise ValueError('Unordered diagnostic rows')
                rows[i] = row
                previous = row.number

    def ramp(self, row, prev, speed):
        # Exclude floor changes, spin-up, coasting and missing evidence.
        if (not prev or row.minimum != prev.minimum or row.minimum not in (0, 31)
                or row.request or not speed or speed < 1400 or row.cpu_pct is None):
            self._base = self._rise = None
        elif row.cpu_pct == row.minimum:
            since = self._base[0] if self._base and self._rise is None else row.ms
            self._rise = None
            self._tagged = False
            self._base = (since, speed)
        elif self._base and row.cpu_pct > row.minimum:
            if self._rise is None:
                if prev.ms-self._base[0] < 5000:
                    self._base = None
                    return
                self._rise = row.ms
            elif (not self._tagged and row.ms-self._rise >= 750
                  and speed >= self._base[1]+200):
                self._tagged = True
                self.ramps += 1
                row.events.append('Possible firmware ramp')
        else:
            self._base = self._rise = None

    def observe(self, sample, number, ms):
        source = sample.get('power_source')
        profile = sample.get('power_profile')
        turbo = sample.get('turbo_enabled')
        freq = sample.get('cpu_freq_mhz')
        row = Row(number, ms, sample['cpu'], sample.get('intel'), sample['gpu'],
                  sample.get('watts'), sample.get('quiet_floor'), sample.get('cpu_pct'),
                  sample.get('gpu_pct'), sample['cpu_periods'], sample['gpu_periods'],
                  sample.get('quiet_start'), list(sample.get('sensor_events', ())),
                  source if source in POWER_SOURCES else None,
                  profile if profile in POWER_PROFILES else None,
                  turbo if type(turbo) is bool else None,
                  freq if type(freq) is int and 0 < freq <= 10000 else None)
        prev = self.recent[-1] if self.recent else None
        if prev is None or not 0 <= ms-prev.ms <= 3000:
            prev = None
            self._start = [None, None]
        for i, chip in enumerate(('CPU', 'GPU')):
            key = chip.lower()+'_periods'
            periods = getattr(row,key)
            speed, status = checked(periods)
            if status in ('disputed','replaced') or len(periods) == 3:
                self.disagreements[i] += 1
                row.events.append(chip+' recheck')
            if speed is None:
                self.missing[i] += 1
            else:
                self.verified_peaks[i] = max(self.verified_peaks[i] or 0,speed)
            if i == 0:
                self.ramp(row, prev, speed)
            before = checked(getattr(prev,key))[0] if prev else None
            if speed and before == 0:
                self._start[i] = ms
                if i == 0 and row.minimum == prev.minimum == 0 and not row.request:
                    self.possible += 1
                    row.events.append('Possible firmware start')
                else:
                    row.events.append(chip+' start')
            if not speed:
                self._start[i] = None
            if (self._start[i] is not None and ms-self._start[i] <= 5000
                    and fan_rpm(periods[0]) >= 4000):
                row.events.append(chip+' high startup')
                self._start[i] = None

        # Freeze the five preceding and five following polls around an event.
        # Overlapping windows are deduplicated by sample number on export.
        for window, end in zip(self.windows, self._ends):
            if number <= end:
                window.append(row)
        if row.events or row.request:
            self.windows.append(self.recent[-WINDOW:]+[row])
            self._ends.append(number + WINDOW)
            del self._ends[:-MAX_EVENTS]
            del self.windows[:-MAX_EVENTS]
        self.recent.append(row)
        del self.recent[:-RECENT]
        return checked(row.cpu_periods)[0]

    def rows(self):
        samples = {r.number:r for w in self.windows for r in w}
        samples.update({r.number:r for r in self.recent})
        return [samples[n] for n in sorted(samples)]

    def event_text(self):
        lines = []
        for row in reversed(self.rows()):
            if not row.events and not row.request:
                continue
            tags = row.events + ([f'Quiet request ({row.request})'] if row.request else [])
            lines.append(f'{row.ms/1000:.1f} s   '+', '.join(tags))
            context = f'CPU {row.cpu} °C   ·   GPU {row.gpu} °C'
            if row.minimum is not None:
                context += f'   ·   Quiet minimum {row.minimum}%'
            if row.watts is not None:
                context += f'   ·   {row.watts:.1f} W'
            lines.append(context)
            if row.power_text():
                lines.append(row.power_text())
            for chip, periods, pct in [('CPU',row.cpu_periods,row.cpu_pct),
                                       ('GPU',row.gpu_periods,row.gpu_pct)]:
                if chip == 'GPU' and not any(t.startswith(chip) for t in tags):
                    continue
                rpm,status = checked(periods)
                raw = ' / '.join(str(fan_rpm(t)) for t in periods)
                ec = '—' if pct is None else f'{pct}%'
                lines.append(f'{chip}   EC {ec}   ·   {raw} RPM   ·   {status}   ·   checked {display(rpm)} RPM')
            lines.append('')
        return '\n'.join(lines) or 'No starts or disagreements recorded.'

    def summary(self):
        return (f'Checked peak   CPU {display(self.verified_peaks[0])} RPM   ·   '
                f'GPU {display(self.verified_peaks[1])} RPM\n'
                f'Disagreements   CPU {self.disagreements[0]}   ·   GPU {self.disagreements[1]}'
                f'     Unverified   CPU {self.missing[0]}   ·   GPU {self.missing[1]}\n'
                f'Possible firmware starts during Quiet fan stop   {self.possible}\n'
                f'Possible firmware ramps at unchanged minimum   {self.ramps}')

    def table(self):
        lines = ['     s   CPU Intel CPU raw Checked EC% Min%      W   GPU GPU raw Checked EC%   Source    Power profile    Turbo    MHz']
        for r in reversed(self.recent):
            values = [r.ms//1000,r.cpu,r.intel,fan_rpm(r.cpu_periods[0]),
                      checked(r.cpu_periods)[0],r.cpu_pct,r.minimum,r.watts,r.gpu,
                      fan_rpm(r.gpu_periods[0]),checked(r.gpu_periods)[0],r.gpu_pct]
            lines.append(' '.join(display(v).rjust(w) for v,w in zip(
                values,(6,5,5,7,7,3,4,6,5,7,7,3))) +
                         f'   {display(r.power_source):<9} {display(r.power_profile):<15} '
                         f'{display(None if r.turbo_enabled is None else int(r.turbo_enabled)):>5} {display(r.cpu_freq_mhz):>6}')
        return '\n'.join(lines)


class Recording:
    """Compress whole blocks in RAM. The UI keeps only its short rolling trace."""
    def __init__(self):
        self.blocks = []
        self.pending = []

    def append(self, row):
        self.pending.append(row)
        if len(self.pending) == 256:
            self.blocks.append(self.encode())
            self.pending.clear()

    def encode(self):
        data = ''.join(json.dumps(row, separators=(',', ':'))+'\n' for row in self.pending)
        return gzip.compress(data.encode('ascii'), compresslevel=1, mtime=0)

    def snapshot(self):
        # Older blocks are immutable. Copy at most 255 recent rows at export.
        return tuple(self.blocks) + ((self.encode(),) if self.pending else ())


def archived_rows(source, samples, seconds):
    def lines():
        if isinstance(source, tuple):
            for block in source:
                yield from gzip.decompress(block).splitlines()
        else:
            with gzip.open(source, 'rb') as log:
                while line := log.readline(2048):
                    if not line.endswith(b'\n'):
                        raise ValueError('Bad archive line')
                    yield line

    previous = -1
    count = 0
    try:
        for count, line in enumerate(lines(), 1):
            values = json.loads(line)
            if not isinstance(values, list):
                raise ValueError('Bad archive row')
            row = Row(*values)
            row.validate(samples, seconds)
            if row.number != count or row.ms < previous:
                raise ValueError('Incomplete recording')
            previous = row.ms
            yield row
        if count != samples:
            raise ValueError('Recording ended early')
    except (EOFError, zlib.error, RecursionError, TypeError) as error:
        raise ValueError('Damaged recording') from error


def csv_snapshot(run):
    """Freeze the range before a worker begins reading or exporting the run."""
    if run.diagnostics:
        if run._recording is not None:
            rows = archived_rows(run._recording.snapshot(), run.samples, run.seconds)
        elif run.archive:
            rows = archived_rows(run._archive_path, run.samples, run.seconds)
        else:
            rows = run.diagnostics.rows()
    else:
        rows = list(run.trace)
    return copy.copy(run), rows


def write_csv(stream, snapshot):
    run, rows = snapshot
    writer = csv.writer(stream)
    # Profile names can be user-defined spreadsheet formulas.
    name = run.profile
    if name.lstrip().startswith(('=', '+', '-', '@')):
        name = "'"+name
    prefix = [run.started,run.kind,name]
    columns = ['started_local','run_kind','profile']
    suffix = [run.app_version, run.end_reason]
    metadata = POWER_COLUMNS + ['app_version', 'end_reason']
    if run.diagnostics:
        columns += ['sample','elapsed_ms','ec_cpu_c','intel_c','ec_gpu_c','package_w',
                    'quiet_min_pct','ec_cpu_pct','ec_gpu_pct','quiet_start','events']
        for chip in ('cpu','gpu'):
            columns += [chip+'_'+key for key in ('raw_rpm','checked_rpm','check',
                                                 'period_1','period_2','period_3')]
        writer.writerow(columns + metadata)
        for row in rows:
            writer.writerow(prefix+row.csv_fields()+suffix)
    else:
        writer.writerow(columns+['elapsed_s','ec_cpu_c','intel_c','cpu_raw_rpm',
                                 'ec_gpu_c','gpu_raw_rpm','quiet_min_pct'] + metadata)
        for row in rows:
            writer.writerow(prefix+row+[None]*len(POWER_COLUMNS)+suffix)


def csv_text(run):
    stream = io.StringIO(newline='')
    write_csv(stream, csv_snapshot(run))
    return stream.getvalue()
