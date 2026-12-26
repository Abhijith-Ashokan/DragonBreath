"""Time and rotation decisions only. No disk, device or clock access."""
import math
import statistics

from .profiles import CAL_STEPS, GPU_STEPS, CPU, CPU_T, GPU_T, QUIET_IDLE
from .sensors import temperature_fault

DOWN_DELAY = 30
WARM_SECONDS = 5
FAST_TEMP, FAST_DELAY = 46, 5
FAST_47_DELAY = 5
LOW_DWELL = 10


class QuietPolicy:
    """Start at a known running request before using the measured idle setting."""
    def __init__(self):
        self.floor = CPU[1]
        self.reason = 'Starting CPU fan'
        self.spin_since = None
        self.last_sample = None
        self.confirmed = False
        self.deadlines = {}
        self.warm_since = None
        self.fast_until = None
        self.fast_47_until = None
        self.fast_release = False
        self.idle_since = None
        self.window = []
        self.proven = False

    def observe(self, sample, now, elapsed):
        """Check readings against the request in force before this sample."""
        rpm = sample['cr']
        if self.last_sample is not None and now - self.last_sample > 3:
            return 'Quiet readings interrupted.'
        self.last_sample = now
        if not self.confirmed:
            if 1600 <= rpm <= 6500:
                if self.spin_since is None:
                    self.spin_since = now
                self.confirmed = now - self.spin_since >= 3
            else:
                self.spin_since = None
            if not self.confirmed and elapsed >= 8:
                return 'CPU startup rotation missing or unconfirmed.'
        if self.confirmed and not 1400 <= rpm <= 6500:
            return f'Quiet stopped · unexpected CPU speed {rpm} RPM.'

        if self.floor != QUIET_IDLE or sample['cpu'] > CPU_T[0]:
            self.window.clear()
            self.idle_since = None
        elif self.idle_since is None:
            self.idle_since = now
        elif now - self.idle_since >= 10:
            if not self.window or now - self.window[-1][0] >= 0.75:
                self.window.append((now, rpm))
            self.window = self.window[-20:]
            if len(self.window) >= 12 and now - self.window[0][0] >= 12:
                values = [value for _, value in self.window]
                median = statistics.median(values)
                self.proven = median <= 2200 and max(values) - min(values) <= median * 0.15
        return ''

    def thermal_floor(self, temp, now, minimum):
        """Filter the extra minimum only. Firmware temperature steps stay intact."""
        moderate = CPU[1]
        self.fast_release = False
        mild = CPU_T[0] < temp <= CPU_T[1]
        if not mild:
            self.warm_since = None
        elif self.warm_since is None:
            self.warm_since = now

        if temp > CPU_T[0]:
            self.fast_until = None
            # An active hold must cool continuously. A new mild rise needs
            # five elapsed seconds, even if it woke a stopped fan.
            if (not mild or self.floor > moderate or moderate in self.deadlines
                    or now - self.warm_since >= WARM_SECONDS):
                self.deadlines[moderate] = None
            if self.floor >= moderate:
                minimum = max(minimum, moderate)
        elif moderate in self.deadlines:
            if self.deadlines[moderate] is None:
                self.deadlines[moderate] = now + DOWN_DELAY
            if temp > FAST_TEMP:
                self.fast_until = None
            elif self.fast_until is None:
                self.fast_until = now + FAST_DELAY
            normal_done = now >= self.deadlines[moderate]
            fast_done = self.fast_until is not None and now >= self.fast_until
            if normal_done or fast_done:
                self.fast_release = not normal_done
                del self.deadlines[moderate]
                self.fast_until = None

        if temp > FAST_TEMP or self.floor != CPU[2] or CPU[2] not in self.deadlines:
            self.fast_47_until = None
        elif self.fast_47_until is None:
            self.fast_47_until = now + FAST_47_DELAY
        elif now >= self.fast_47_until and self.confirmed:
            # A hot step installs a shadow 40% hold too. Release both after
            # verified cooling so a short spike can return directly to 31%.
            del self.deadlines[CPU[2]]
            self.deadlines.pop(moderate, None)
            self.fast_until = self.fast_47_until = None
            self.fast_release = True

        # Keep the independent 30 s deadlines even during a fast cooldown.
        # Higher steps (65 °C and up) never use the 47% shortcut.
        for threshold, speed in zip(CPU_T[1:], CPU[2:]):
            if temp > threshold:
                self.deadlines[speed] = None
            elif speed in self.deadlines:
                if self.deadlines[speed] is None:
                    self.deadlines[speed] = now + DOWN_DELAY
                if now >= self.deadlines[speed]:
                    del self.deadlines[speed]

        floor = max([minimum, *self.deadlines])
        if floor > moderate:
            self.warm_since = None
        return floor

    def thermal_reason(self, now):
        if self.floor == QUIET_IDLE and self.warm_since is not None:
            left = math.ceil(self.warm_since + WARM_SECONDS - now)
            return f'51–57 °C · 40% hold in {left} s if sustained'
        if self.floor <= QUIET_IDLE:
            return ''
        threshold = CPU_T[CPU[1:].index(self.floor)]
        end = self.deadlines.get(self.floor)
        if end is None:
            return f'Cooling above {threshold} °C'
        fast_end = {CPU[1]: self.fast_until, CPU[2]: self.fast_47_until}.get(self.floor)
        if fast_end is not None and fast_end < end:
            if now >= fast_end:
                return 'Confirming rotation before cooldown'
            return f'Hold · ≤{FAST_TEMP} °C for {math.ceil(fast_end-now)} s more'
        return f'Hold after exceeding {threshold} °C · {math.ceil(end-now)} s left'

    def trial_error(self, now):
        return '' if self.proven else 'Quiet could not verify stable 31% idle rotation.'

    def update(self, temp, now):
        self.floor = self.thermal_floor(temp, now, QUIET_IDLE if self.confirmed else CPU[1])
        if not self.confirmed:
            self.reason = 'Confirming rotation'
        else:
            self.reason = self.thermal_reason(now) or 'Continuous idle'
        return self.floor


START_TEMP, STOP_TEMP = 46, 41
START_DELAY = 3
RUN_MINIMUM, COOL_INTERVAL = 60, 30
REST_INTERVAL = 3


class FanStopPolicy(QuietPolicy):
    """Default Quiet mode. Release to firmware at idle and test direct starts."""
    def __init__(self, trial):
        super().__init__()
        self.trial = trial
        self.floor = 0
        self.reason = 'Waiting for rest' if trial else 'Fan stop allowed'
        self.rest_since = self.run_since = self.cool_since = None
        self.start_since = None
        self.requested_at = None
        self.low_since = None
        self.started_trial = False
        self.released = False
        self.cycle_verified = False
        self.start_peak = 0

    def observe(self, sample, now, elapsed):
        if self.last_sample is not None and now - self.last_sample > 3:
            return 'Quiet readings interrupted.'
        rpm, temp = sample['cr'], sample['cpu']
        if not self.floor:
            self.last_sample = now
            if rpm > 6500:
                return 'Invalid CPU speed while checking for fan stop.'
            if rpm:
                self.rest_since = None
            elif self.rest_since is None:
                self.rest_since = now
            if self.trial:
                if not self.started_trial:
                    if temp >= START_TEMP or elapsed >= 35:
                        return 'Could not verify a cool, stopped CPU fan. Retry at idle.'
                elif self.released:
                    self.cycle_verified = self.rested(now) and self.proven
            return ''

        if not self.confirmed:
            if rpm > 6500:
                return 'Implausible CPU startup speed.'
            if self.trial and (temp > CPU_T[0] or self.floor != QUIET_IDLE):
                return 'CPU warmed before the direct 31% start was verified.'
            self.start_peak = max(self.start_peak, rpm)
            if self.run_since is None and rpm >= 1600:
                self.run_since = now
            if self.run_since is not None and rpm < 1400:
                return 'CPU rotation lost during the direct start.'
            if self.run_since is None and now - self.requested_at >= 5:
                return 'CPU fan did not start. Use continuous Quiet.'
        fault = super().observe(sample, now, now - self.requested_at)
        if fault:
            return fault
        if temp > STOP_TEMP or not self.confirmed:
            self.cool_since = None
        elif self.cool_since is None:
            self.cool_since = now
        return ''

    def rested(self, now):
        return self.rest_since is not None and now - self.rest_since >= REST_INTERVAL

    def start_ready(self, temp, now):
        """Qualify only a mild wake from a zero floor in applied Quiet."""
        if temp > CPU_T[0]:
            return True
        if temp < START_TEMP:
            self.start_since = None
            self.reason = 'Fan stop allowed · waiting for 46 °C'
            return False
        if self.start_since is None:
            self.start_since = now
        remaining = START_DELAY - (now - self.start_since)
        if remaining > 0:
            self.reason = f'46–50 °C · start in {math.ceil(remaining)} s if sustained'
            return False
        return True

    def update(self, temp, now):
        if not self.floor:
            # One deliberate idle start per trial. Applied sessions wait for heat.
            if self.trial:
                start = not self.started_trial and self.rested(now)
                self.reason = ('Verifying return to zero' if self.released else 'Waiting for 0 RPM')
                if self.cycle_verified:
                    self.reason = 'Start and stop verified'
            else:
                start = self.start_ready(temp, now)
            if not start:
                return 0
            self.start_since = None
            self.started_trial = self.trial
            self.requested_at = now
            self.rest_since = None
            self.confirmed = False
            self.spin_since = self.run_since = self.cool_since = None
            self.idle_since = None
            self.window.clear()

        # Keep every warmer EC step intact, including while confirming rotation.
        previous = self.floor
        self.floor = self.thermal_floor(temp, now, QUIET_IDLE)
        if self.floor != QUIET_IDLE:
            self.low_since = None
        elif previous > QUIET_IDLE:
            self.low_since = now
        reason = self.thermal_reason(now)
        if reason:
            self.reason = reason
        elif not self.confirmed:
            self.reason = 'Checking direct start'
        elif self.low_since is not None and now - self.low_since < LOW_DWELL:
            self.reason = f'31% after cooling · {math.ceil(self.low_since+LOW_DWELL-now)} s left'
        elif now - self.run_since < RUN_MINIMUM:
            self.reason = f'Minimum run · {math.ceil(RUN_MINIMUM-(now-self.run_since))} s left'
        elif self.cool_since is None:
            self.reason = 'Waiting for 41 °C or lower'
        elif now - self.cool_since < COOL_INTERVAL:
            self.reason = f'Cooling · {math.ceil(COOL_INTERVAL-(now-self.cool_since))} s left'
        else:
            self.floor = 0
            self.released = True
            self.confirmed = False
            self.reason = 'Fan stop allowed'
        return self.floor

    def trial_error(self, now):
        if not self.proven:
            return 'Could not verify stable 31% rotation.'
        if not self.cycle_verified or self.floor or not self.rested(now):
            return 'Return to 0 RPM unconfirmed. Keep continuous Quiet or retry at idle.'
        return ''


CAL_STEP_SECONDS = 20
CAL_SETTLE = 12


class CurveHolds:
    """Hold only extra airflow. The edited curves remain the lower bound."""
    def __init__(self, pair, durations, now):
        self.pair = pair
        self.durations = durations
        self.until = [{}, {}]
        self.last = now

    def update(self, sample, now):
        if not 0 <= now-self.last <= 3:
            raise ValueError('Custom curve readings interrupted.')
        self.last = now
        rows = []
        for row, chip, temps, seconds, deadlines in zip(
                self.pair, ('cpu', 'gpu'), (CPU_T, GPU_T), self.durations, self.until):
            if seconds:
                for threshold, speed in zip(temps, row[1:]):
                    if speed <= row[0]:
                        continue
                    if sample[chip] > threshold:
                        deadlines[threshold] = None
                    elif threshold in deadlines:
                        if deadlines[threshold] is None:
                            deadlines[threshold] = now + seconds
                        elif now >= deadlines[threshold]:
                            del deadlines[threshold]
            floor = row[temps.index(max(deadlines))+1] if deadlines else row[0]
            rows.append(tuple(max(floor, value) for value in row))
        return tuple(rows)


class Calibration:
    def __init__(self, now, gpu=False):
        self.gpu = gpu
        self.steps = GPU_STEPS if gpu else CAL_STEPS
        self.chip = 'GPU' if gpu else 'CPU'
        self.key = 'gr' if gpu else 'cr'
        self.started = self.last = self.step_start = now
        self.rows = []
        self.samples = []
        self.spinning = False
        self.speed = self.steps[0]

    def observe(self, s, now):
        """Return a reason to end, or an empty string to continue."""
        age = now-self.step_start
        rpm = s[self.key]
        fault = temperature_fault(s, calibration=True)
        if fault:
            return fault
        if now-self.last > 3 or now-self.started >= 135:
            return 'Calibration timed out or readings were interrupted.'
        self.last = now
        if not self.spinning and age < 6 and rpm < 1200:
            return ''
        if not 1200 <= rpm <= 6000:
            return f'{self.chip} fan stopped or RPM outside calibration limits.'
        self.spinning = True
        if self.rows and rpm < 0.7*self.rows[-1]['rpm']:
            return f'{self.chip} speed dropped too quickly.'
        if age < CAL_SETTLE:
            return ''
        # Avoid counting bursts of requests as independent samples.
        if not self.samples or now-self.samples[-1][0] >= 0.75:
            self.samples.append((now, rpm))
        if age < CAL_STEP_SECONDS:
            return ''
        if len(self.samples) < 6 or self.samples[-1][0]-self.samples[0][0] < 6:
            return 'Too few independent RPM readings.'
        values = [r for _, r in self.samples]
        mid = round(statistics.median(values))
        if max(values)-min(values) > 0.1*mid:
            return 'RPM did not settle.'
        if not self.rows and mid < 1800:
            return f'Unexpectedly slow {self.steps[0]}% baseline.'
        if self.gpu and self.rows and mid < self.rows[-1]['rpm']*0.9:
            return 'GPU speed fell unexpectedly.'
        if not self.gpu and self.rows and mid > self.rows[-1]['rpm']*1.1:
            return 'CPU speed rose unexpectedly.'
        self.rows.append(dict(speed=self.speed, rpm=mid, low=min(values), high=max(values)))
        if len(self.rows) == len(self.steps):
            return 'Calibration complete.'
        return ''

    def advance(self, now):
        self.speed = self.steps[len(self.rows)]
        self.step_start = now
        self.samples.clear()

    def status(self, now, active):
        age = max(0, now-self.step_start)
        return dict(chip=self.chip, rows=list(self.rows), speed=self.speed if active else None,
                    remaining=max(0, math.ceil(CAL_STEP_SECONDS-age)) if active else 0,
                    phase='Settling' if age < CAL_SETTLE else 'Measuring')
