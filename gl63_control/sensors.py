"""Read and corroborate telemetry without issuing hardware writes."""
from .hardware import BOOST, MODE
from .profiles import check


def temperature_fault(sample, calibration=False):
    """Distinguish sensor plausibility from idle-only calibration limits."""
    for sensor in ('cpu', 'gpu'):
        degrees = sample[sensor]
        if not 10 <= degrees <= 110:
            return f'Temperature reading invalid · {sensor.upper()} {degrees} °C.'
        if calibration and degrees >= 50:
            return f'Idle temperature limit reached · {sensor.upper()} {degrees} °C.'
    return ''


def heat_warning(sample):
    if sample['cpu'] >= 80 or sample['gpu'] >= 75:
        return (f"High temperature · CPU {sample['cpu']} °C · GPU {sample['gpu']} °C. "
                "Reduce load and check fan speeds.")
    return ''


def fan_rpm(period):
    return 478000 // period if period else 0


def agree(first, second):
    # Never conflate a stop with rotation, even at very low speed.
    if first == second:
        return True
    return min(first, second) > 0 and abs(first-second) <= max(first, second)*0.05


def same_band(first, second):
    # A numerical match must also agree on eligibility for each RPM guard.
    return (agree(first, second)
            and all((first < edge) == (second < edge)
                    for edge in (400, 1400, 1600, 6501, 12001)))


def checked(periods):
    """Choose one measured RPM from an agreeing pair. Never average a stall."""
    speeds = [fan_rpm(t) for t in periods]
    for i, first in enumerate(speeds):
        if first > 12000:
            continue
        if any(same_band(first, other) for other in speeds[i+1:]):
            return first, 'matched' if i == 0 else 'replaced'
    return None, 'unavailable' if len(periods) < 2 else 'disputed'


def turbo_label(enabled):
    return 'Turbo unknown' if enabled is None else ('Turbo allowed' if enabled else 'Turbo off')


class SensorReader:
    def __init__(self, io):
        self.io = io
        self.corrected = set()

    def val(self, addr):
        return self.io.get(addr)[0]

    def period(self, address):
        return int.from_bytes(self.io.get(address, 2), 'big')

    def readings(self):
        cpu, gpu = self.val(0x68), self.val(0x80)
        cp, gp = self.period(0xcc), self.period(0xca)
        return dict(cpu=cpu, gpu=gpu, cr=fan_rpm(cp), gr=fan_rpm(gp),
                    cpu_period=cp, gpu_period=gp,
                    mode=self.val(MODE), boost=bool(self.val(BOOST) & 128))

    def fan_periods(self, first, address, *, active):
        read = getattr(self.io, 'get_once', self.io.get)
        periods = [first]
        for _ in range(2):
            try:
                periods.append(int.from_bytes(read(address, 2), 'big'))
            except OSError:
                # A failed extra read consumes a slot. Monitoring is best effort.
                if not active:
                    break
                continue
            if same_band(fan_rpm(first), fan_rpm(periods[-1])):
                break
        return periods

    def diagnostics(self, sample, *, active):
        """Keep all raw evidence alongside the original dashboard values."""
        read = getattr(self.io, 'get_once', self.io.get)
        for chip, counter, percent in (('cpu', 0xcc, 0x71), ('gpu', 0xca, 0x89)):
            sample[chip+'_periods'] = self.fan_periods(sample[chip+'_period'], counter, active=active)
            try:
                value = read(percent)[0]
                if value <= 100:
                    sample[chip+'_pct'] = value
            except OSError:
                pass

    def recheck_temperatures(self, sample, events):
        # Never filter a plausible high temperature or reuse an earlier poll.
        for chip, address in (('cpu', 0x68), ('gpu', 0x80)):
            first = sample[chip]
            if 10 <= first <= 110:
                continue
            values = [first]
            try:
                for _ in range(2):
                    values.append(self.val(address))
            except OSError:
                pass
            events.append(chip.upper() + ' temperature recheck ' + '/'.join(map(str, values)))
            if len(values) == 3 and all(10 <= t <= 110 for t in values[1:]):
                sample[chip] = max(values[1:])
            # Otherwise leave the invalid value for the existing fault guard.

    def control_readings(self, sample):
        verified = sample.copy()
        corrected = set()
        for chip, key in (('cpu', 'cr'), ('gpu', 'gr')):
            rpm, status = checked(sample[chip+'_periods'])
            if rpm is None:
                return None, chip.upper() + ' RPM unconfirmed.'
            if status == 'replaced':
                # Repeated contradictions can mask a stuck primary sensor.
                if chip in self.corrected:
                    return None, chip.upper() + ' RPM repeatedly contradicted.'
                corrected.add(chip)
            verified[key] = rpm
        self.corrected = corrected
        return verified, ''

    def transition_readings(self, sample):
        # A journal write can take time. Get a fresh pair before a Quiet change.
        fresh = self.readings()
        events = sample['sensor_events']
        self.recheck_temperatures(fresh, events)
        periods = self.fan_periods(fresh['cpu_period'], 0xcc, active=True)
        rpm, status = checked(periods)
        if len(periods) == 3 or status != 'matched' or rpm != fresh['cr']:
            events.append('CPU transition periods ' + '/'.join(map(str, periods)))
        check(rpm is not None, 'CPU RPM unconfirmed before Quiet change.')
        if status == 'replaced':
            check('cpu' not in self.corrected, 'CPU RPM repeatedly contradicted.')
            self.corrected.add('cpu')
        fresh['cr'] = rpm
        return fresh
