"""Read-only fan comparisons and calibration history. Never grants approval."""
from dataclasses import dataclass, field
from datetime import datetime
import json
import re
from statistics import median

from gl63_control.hardware import AUTO
from gl63_control.profiles import CAL_STEPS, GPU_STEPS
from desktop.preferences import atomic_text
from version import VERSION


@dataclass
class Settled:
    """Summarise matched RPM at the same reported duty, excluding spin-up."""
    totals: dict = field(default_factory=dict)

    def __post_init__(self):
        self._duty = self._last = self._counted = None

    def observe(self, duty, rpm, ms):
        if not duty or not rpm or not 400 <= rpm <= 12000:
            self._duty = None
            return
        if duty != self._duty or not 0 <= ms-self._last <= 3000:
            self._since = ms
            self._counted = None
        self._last, self._duty = ms, duty
        if ms-self._since < 12000 or (self._counted is not None and ms-self._counted < 750):
            return
        self._counted = ms
        entry = self.totals.setdefault(str(duty), [0, 0])
        entry[0] += 1
        entry[1] += rpm

    def validate(self, samples):
        valid = {str(n) for n in range(1, 101)}
        if not isinstance(self.totals, dict):
            raise ValueError('Invalid speed history')
        count = 0
        for key, pair in self.totals.items():
            if (key not in valid or type(pair) is not list or len(pair) != 2 or
                    any(type(v) is not int for v in pair) or not 1 <= pair[0] <= samples or
                    not 400*pair[0] <= pair[1] <= 12000*pair[0]):
                raise ValueError('Invalid duty summary')
            count += pair[0]
        if count > samples:
            raise ValueError('Excess speed readings')

    def means(self):
        return {key: total/count for key, (count, total) in self.totals.items() if count >= 10}


def health(run, older):
    lines = []
    for chip, field_name in [('CPU', 'fan'), ('GPU', 'gpu_fan')]:
        fan = getattr(run, 'checked_'+field_name)
        current = fan.settled.means() if fan and fan.settled else {}
        if not current:
            lines.append(chip+' · Insufficient settled readings')
            continue
        history = []
        for other in older:
            previous = getattr(other, 'checked_'+field_name)
            if (other.kind != 'boost' and not other.interrupted and
                    other.end_reason not in ('controller_fault', 'temperature_limit') and
                    previous and previous.settled):
                history.append(previous.settled.means())
        for duty, speed in sorted(current.items(), key=lambda pair: int(pair[0])):
            baseline = [entry[duty] for entry in history if duty in entry][:5]
            text = f'{chip} at {duty}% · {speed:,.0f} RPM'
            if len(baseline) < 3:
                text += f' · Building baseline ({len(baseline)}/3 earlier runs)'
            else:
                ref = median(baseline)
                change = speed/ref-1
                text += f' · {change:+.1%} vs {ref:,.0f} RPM ({len(baseline)} runs)'
                if abs(speed-ref) >= ref*0.15:
                    text += ' · Review speed change'
            lines.append(text)
    lines.append('Compared at the same reported EC duty. A change alone cannot diagnose fan wear.')
    return '\n'.join(lines)


def comparison(run):
    result = []
    for chip, fan in [('CPU', run.checked_fan or run.fan), ('GPU', run.checked_gpu_fan or run.gpu_fan)]:
        if not fan:
            continue
        temp = '—'
        if fan.temperatures:
            mean, p95 = fan.temperature_summary()
            temp = f'{mean:.1f} °C avg · {p95} °C p95'
        result.append(f'{chip}   {temp}  ·  {fan.share(fan.high_ms)} above 2,200 RPM'
                      f'  ·  {fan.starts} starts  ·  {fan.share(fan.stopped_ms)} stopped')
    if run.diagnostics and run.diagnostics.recent:
        context = run.diagnostics.recent[-1].power_text()
        if context:
            result.append('Latest   '+context)
    return '\n'.join(result)


class Calibrations:
    def __init__(self, path):
        self.path = path
        self.entries = []
        self.error = ''
        self.started = None
        try:
            if path.exists():
                with path.open(encoding='utf-8') as stream:
                    data = stream.read(65537)
                if len(data) > 65536:
                    raise ValueError
                items = json.loads(data)
                if type(items) is not list or len(items) > 30:
                    raise ValueError
                for item in items:
                    self.validate(item)
                self.entries = items
        except (OSError, ValueError, TypeError, RecursionError, KeyError):
            self.error = 'Could not load calibration history. New results stay in memory.'

    @staticmethod
    def validate(entry):
        if type(entry) is not dict or set(entry) != {'started','version','chip','rows'}:
            raise ValueError
        datetime.fromisoformat(entry['started'])
        if not re.fullmatch(r'[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}', entry['version']):
            raise ValueError
        steps = {'CPU': CAL_STEPS, 'GPU': GPU_STEPS}[entry['chip']]
        rows = entry['rows']
        if type(rows) is not list or not 1 <= len(rows) <= len(steps):
            raise ValueError
        for step, row in zip(steps, rows):
            if (type(row) is not dict or set(row) != {'speed','low','rpm','high'}
                    or any(type(v) is not int for v in row.values())
                    or row['speed'] != step or not 1200 <= row['low'] <= row['rpm'] <= row['high'] <= 6000):
                raise ValueError

    def update(self, sample):
        if sample.get('active') == 'calibrate':
            if not self.started:
                self.started = datetime.now().astimezone().isoformat(timespec='seconds')
            return
        started, self.started = self.started, None
        cal = sample.get('calibration') or {}
        if (not started or not cal.get('rows') or sample.get('active') or sample.get('pending')
                or sample.get('mode') != AUTO or sample.get('boost') or not sample.get('original') or cal.get('speed') is not None):
            return
        entry = dict(started=started, version=VERSION, chip=cal.get('chip','CPU'), rows=cal['rows'])
        try:
            self.validate(entry)
            self.entries = [entry, *self.entries[:29]]
            if not self.error:
                atomic_text(self.path, json.dumps(self.entries)+'\n')
        except (ValueError, KeyError, TypeError, OSError):
            self.error = 'Could not save calibration history.'

    def text(self):
        lines = [self.error] if self.error else []
        for entry in self.entries:
            chip = entry['chip']
            steps = GPU_STEPS if chip == 'GPU' else CAL_STEPS
            status = 'Complete' if len(entry['rows']) == len(steps) else 'Partial'
            lines.append(f"{chip} · {entry['started'][:19].replace('T',' ')} · {status} · v{entry['version']}")
            lines.append('   ·   '.join(f"{r['speed']}%  {r['rpm']:,} RPM ({r['low']:,}–{r['high']:,})"
                                      for r in entry['rows']))
        return '\n'.join(lines) or 'No completed calibration steps yet.'
