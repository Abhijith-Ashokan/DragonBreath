#!/usr/bin/python3 -I
"""DragonBreath • single-model EC helper. All hardware access is confined to this file.
Installed root-owned. The GUI runs separately as the desktop user.
"""
import contextlib
import errno
import fcntl
import json
import math
import os
from pathlib import Path
import select
import signal
import statistics
import subprocess
import sys
import time

FW = b"16P6EMS1.104"
CPU_T, GPU_T = (50,57,64,71,78,85), (55,60,65,70,75,80)
CPU, GPU = (0,40,47,54,61,68,75), (0,53,59,65,71,77,83)
FIXED_PRESETS = {
    'Steady': ((40,) + CPU[1:], GPU),
    'Performance': ((42,49,56,65,75,86,100), (53,57,65,72,80,90,100)),
}
AUTO, ADV = 0x0c, 0x8c
MODE, BOOST = 0xf4, 0x98
PARAM = Path('/sys/module/ec_sys/parameters/write_support')
DEVICE = '/sys/kernel/debug/ec/ec0/io'
STATE = Path('/var/lib/gl63-fans')
# Only these bytes may ever be changed. Preserve all unrelated boost flags.
ALLOW = {MODE, BOOST, *range(0x72,0x79), *range(0x8a,0x91)}
clock = lambda: time.clock_gettime(time.CLOCK_BOOTTIME)

def check(condition, msg):
    if not condition:
        raise ValueError(msg)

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


def check_machine():
    for key, expected in [('product_name','GL63 8RC'),('board_name','MS-16P6')]:
        check((Path('/sys/class/dmi/id')/key).read_text().strip()==expected,
              'This edition requires the MSI GL63 8RC, board MS-16P6.')

def curves(cpu,gpu):
    for seq,floor in ((cpu,CPU),(gpu,GPU)):
        check(type(seq) in (tuple,list) and len(seq)==7,'Seven points required.')
        check(all(type(a) is int and b<=a<=100 for a,b in zip(seq,floor)),
              'Keep every point at or above the stored profile and at most 100%.')
        check(seq[0]==0 or seq[0]>=floor[1], 'Idle must be off or at least the first running step.')
        check(list(seq)==sorted(seq),'Fan speeds must rise or stay level.')
    return tuple(cpu),tuple(gpu)

QUIET_TRIAL = 90
QUIET_IDLE = 31
QUIET_CPU = (QUIET_IDLE,) + CPU[1:]
DOWN_DELAY = 30
WARM_SECONDS = 5
FAST_TEMP, FAST_DELAY = 46, 5
FAST_47_DELAY = 5
LOW_DWELL = 10


def quiet_curve(floor):
    """Only raise lower steps. Higher cooling requests remain available in firmware."""
    return tuple(max(v, floor) for v in CPU)


def quiet_record(row):
    """Accept exact Quiet overlays, including legacy zero-idle recovery records."""
    check(type(row) in (tuple, list) and len(row) == len(CPU)
          and all(type(value) is int for value in row)
          and row[0] in (*CPU, QUIET_IDLE) and tuple(row) == quiet_curve(row[0]),
          'Unknown Quiet recovery table.')
    return tuple(row)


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


STOP_TRIAL = 120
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


# Calibration alone may step below the Quiet idle request.
# A successful run measures sustained rotation, never cold-start ability.
CAL_STEPS = (40, 37, 34, 31, 28, 25)
CAL_STEP_SECONDS = 20
CAL_SETTLE = 12

def calibration_curve(speed):
    check(type(speed) is int and speed in CAL_STEPS, 'Invalid calibration step.')
    return ((speed,)+CPU[1:], GPU)


class Calibration:
    def __init__(self,now):
        self.started=self.last=self.step_start=now
        self.rows=[]
        self.samples=[]
        self.spinning=False
        self.speed=CAL_STEPS[0]

    def observe(self,s,now):
        """Return a reason to end, or an empty string to continue."""
        age=now-self.step_start
        rpm=s['cr']
        fault=temperature_fault(s,calibration=True)
        if fault:
            return fault
        if now-self.last>3 or now-self.started>=135:
            return 'Calibration timed out or readings were interrupted.'
        self.last=now
        if not self.spinning and age<6 and rpm<1200:
            return ''
        if not 1200<=rpm<=6000:
            return 'CPU fan stopped or RPM outside calibration limits.'
        self.spinning=True
        if self.rows and rpm<0.7*self.rows[-1]['rpm']:
            return 'CPU speed dropped too quickly.'
        if age<CAL_SETTLE:
            return ''
        # Avoid counting bursts of requests as independent samples.
        if not self.samples or now-self.samples[-1][0]>=0.75:
            self.samples.append((now,rpm))
        if age<CAL_STEP_SECONDS:
            return ''
        if len(self.samples)<6 or self.samples[-1][0]-self.samples[0][0]<6:
            return 'Too few independent RPM readings.'
        values=[r for _,r in self.samples]
        mid=round(statistics.median(values))
        if max(values)-min(values)>0.1*mid:
            return 'RPM did not settle.'
        if not self.rows and mid<1800:
            return 'Unexpectedly slow 40% baseline.'
        if self.rows and mid>self.rows[-1]['rpm']*1.1:
            return 'CPU speed rose unexpectedly.'
        self.rows.append(dict(speed=self.speed,rpm=mid,low=min(values),high=max(values)))
        if len(self.rows)==len(CAL_STEPS):
            return 'Calibration complete.'
        return ''

    def advance(self,now):
        self.speed=CAL_STEPS[len(self.rows)]
        self.step_start=now
        self.samples.clear()

    def status(self,now,active):
        age=max(0,now-self.step_start)
        return dict(rows=list(self.rows),speed=self.speed if active else None,
                    remaining=max(0,math.ceil(CAL_STEP_SECONDS-age)) if active else 0,
                    phase='Settling' if age<CAL_SETTLE else 'Measuring')


class Hardware:
    def __init__(self):
        check_machine()
        os.umask(0o077)
        STATE.mkdir(mode=0o700,exist_ok=True)
        self.lock=(STATE/'lock').open('a')
        try:
            fcntl.flock(self.lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another DragonBreath session is running. Close it first.')
        if not PARAM.exists():
            subprocess.run(['/usr/sbin/modprobe','ec_sys','write_support=0'],
                           check=True,timeout=8,stdin=subprocess.DEVNULL)
        self.fd=os.open(DEVICE,os.O_RDONLY)
        self.marker=STATE/'restore.json'

    def get_once(self, addr, n=1):
        data = os.pread(self.fd, n, addr)
        if len(data) != n:
            raise OSError(errno.EIO, 'Incomplete controller read.')
        return data

    def get(self,addr,n=1):
        # Bound retries to reads. Never replay a command or a failed write.
        for attempt in range(3):
            try:
                return self.get_once(addr,n)
            except OSError as error:
                if attempt == 2 or error.errno not in (errno.EIO, errno.EAGAIN, errno.EINTR, errno.ETIME, errno.ETIMEDOUT):
                    raise
                time.sleep(0.02)

    def verify_gate(self):
        check(PARAM.read_text().strip() == 'N',
              'EC writes are enabled. Stop other EC tools and check write_support before recovery.')

    def saved(self):
        if self.marker.exists():
            return json.loads(self.marker.read_text())
        return None

    def save(self,data):
        if data is None:
            self.marker.unlink(missing_ok=True)
            return
        temp=self.marker.with_suffix('.tmp')
        with temp.open('w') as f:
            json.dump(data,f)
            f.flush()
            os.fsync(f.fileno())
        temp.replace(self.marker)
        d=os.open(STATE,os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)

    def put(self,addr,value):
        check(addr in ALLOW,'Address denied.')
        # Temporarily open the kernel write gate for this single byte.
        # An existing read-only debugfs node requires root DAC override.
        self.verify_gate()
        try:
            PARAM.write_text('1')
            fd=os.open(DEVICE,os.O_WRONLY)
            try:
                check(os.pwrite(fd,bytes([value]),addr)==1,'Incomplete controller write.')
            finally:
                os.close(fd)
        finally:
            PARAM.write_text('0')
        check(PARAM.read_text().strip()=='N','Could not disable EC writes.')
        check(self.get(addr)==bytes([value]),'Controller did not confirm the change.')

class PackagePower:
    """Optional package 0 only. Expose coarse watts, never the energy counter."""
    ZONE = Path('/sys/class/powercap/intel-rapl:0')

    def __init__(self):
        self.previous = None
        self.retry_after = 0

    def read(self, now):
        if now < self.retry_after:
            return None
        # Avoid turning extra GUI requests into a high-rate power monitor.
        if self.previous and now - self.previous[0] < 0.8:
            return None
        try:
            if (self.ZONE/'name').read_text().strip() != 'package-0':
                raise ValueError
            limit = int((self.ZONE/'max_energy_range_uj').read_text())
            energy = int((self.ZONE/'energy_uj').read_text())
            if not (0 <= energy <= limit and limit > 0):
                raise ValueError
        except (OSError, ValueError):
            self.previous = None
            self.retry_after = now + 30
            return None
        previous = self.previous
        self.previous = (now, energy, limit)
        if previous is None or previous[2] != limit or now - previous[0] > 3:
            return None
        delta = energy - previous[1]
        if delta < 0:
            delta += limit
        watts = delta / (now - previous[0]) / 1_000_000
        return round(watts, 1) if 0 < watts <= 250 else None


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
        if first != 0 and not 400 <= first <= 12000:
            continue
        if any(same_band(first, other) for other in speeds[i+1:]):
            return first, 'matched' if i == 0 else 'replaced'
    return None, 'unavailable' if len(periods) < 2 else 'disputed'


def turbo_label(enabled):
    return 'Turbo unknown' if enabled is None else ('Turbo allowed' if enabled else 'Turbo off')


class IntelTurbo:
    """Only the fixed intel_pstate switch. True means boost is permitted."""
    path = Path('/sys/devices/system/cpu/intel_pstate/no_turbo')
    boot = Path('/proc/sys/kernel/random/boot_id')

    def enabled(self):
        try:
            return {'0': True, '1': False}.get(self.path.read_text(encoding='ascii').strip())
        except (OSError, UnicodeError):
            return None

    def boot_id(self):
        try:
            value = self.boot.read_text(encoding='ascii').strip()
        except (OSError, UnicodeError):
            value = ''
        check(bool(value), 'Cannot identify this boot for Turbo recovery.')
        return value

    def set_enabled(self, enabled):
        value = '0\n' if enabled else '1\n'
        try:
            size = self.path.write_text(value, encoding='ascii')
        except OSError as error:
            raise ValueError('Intel Turbo Boost write failed. Check no_turbo permissions.') from error
        check(size == len(value) and self.enabled() is enabled, 'Intel Turbo Boost readback failed.')


class PresetTrials:
    """Only the live helper uses disk. No desktop data grants approval."""
    def __init__(self, directory=None):
        self.directory = directory
        self.passed = set()
        if directory is not None:
            for name in FIXED_PRESETS:
                try:
                    if self.path(name).read_bytes() == self.receipt(name):
                        self.passed.add(name)
                except OSError:
                    pass

    def path(self, name):
        return self.directory / ('trial-' + name.lower() + '.json')

    @staticmethod
    def receipt(name):
        # Bump the format if the fixed trial requirements change.
        return json.dumps([1, FW.decode(), CPU_T, GPU_T, name, FIXED_PRESETS[name]]).encode()

    def invalidate(self, name):
        if type(name) is str and name in self.passed:
            self.passed.remove(name)
            if self.directory is not None:
                self.path(name).unlink(missing_ok=True)

    def approve(self, name):
        if self.directory is not None:
            path = self.path(name)
            temp = path.with_suffix('.tmp')
            with temp.open('wb') as f:
                f.write(self.receipt(name))
                f.flush()
                os.fsync(f.fileno())
            temp.replace(path)
        self.passed.add(name)


class TransitionFault(ValueError):
    """Keep the pre-restore evidence separate from the Automatic reply."""
    def __init__(self, message, sample):
        super().__init__(message)
        self.sample = sample


class Controller:
    def __init__(self,io,now=clock, power=None, turbo=None, trials=None):
        self.trials = trials or PresetTrials()
        self.preset = None
        self.corrected = set()
        self.turbo = turbo
        self.turbo_boot = None
        self.turbo_requested = False
        self.power=power
        self.io=io
        self.now=now
        self.active=None
        self.approved=self.approved_policy=None
        self.quiet=None
        self.calibration=None
        self.changed=False
        self.notice=''
        self.verify()
        self.pending=io.saved() is not None
        if self.pending:
            self.notice='Interrupted session. Use Restore original before testing.'

    def val(self,addr):
        return self.io.get(addr)[0]

    def verify(self):
        check(self.io.get(0xa0,12)==FW,'EC firmware must be 16P6EMS1.104.')
        check(tuple(self.io.get(0x6a,6))==CPU_T and tuple(self.io.get(0x82,6))==GPU_T,
              'Temperature thresholds differ from the GL63 profile.')

    def tables(self):
        return tuple(self.io.get(0x72,7)),tuple(self.io.get(0x8a,7))

    def period(self, address):
        return int.from_bytes(self.io.get(address, 2), 'big')

    def readings(self):
        cpu, gpu = self.val(0x68), self.val(0x80)
        cp, gp = self.period(0xcc), self.period(0xca)
        return dict(cpu=cpu, gpu=gpu, cr=fan_rpm(cp), gr=fan_rpm(gp),
                    cpu_period=cp, gpu_period=gp,
                    mode=self.val(MODE),boost=bool(self.val(BOOST)&128))

    def fan_periods(self, first, address):
        read = getattr(self.io, 'get_once', self.io.get)
        periods = [first]
        for _ in range(2):
            try:
                periods.append(int.from_bytes(read(address, 2), 'big'))
            except OSError:
                # A failed extra read consumes a slot. Monitoring is best effort.
                if not self.active:
                    break
                continue
            if same_band(fan_rpm(first), fan_rpm(periods[-1])):
                break
        return periods

    def diagnostics(self, sample):
        """Keep all raw evidence alongside the original dashboard values."""
        read = getattr(self.io, 'get_once', self.io.get)
        for chip, counter, percent in (('cpu', 0xcc, 0x71), ('gpu', 0xca, 0x89)):
            sample[chip+'_periods'] = self.fan_periods(sample[chip+'_period'], counter)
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
        for chip, key in (('cpu','cr'), ('gpu','gr')):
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
        periods = self.fan_periods(fresh['cpu_period'], 0xcc)
        rpm, status = checked(periods)
        if len(periods) == 3 or status != 'matched' or rpm != fresh['cr']:
            events.append('CPU transition periods ' + '/'.join(map(str, periods)))
        check(rpm is not None, 'CPU RPM unconfirmed before Quiet change.')
        if status == 'replaced':
            check('cpu' not in self.corrected, 'CPU RPM repeatedly contradicted.')
            self.corrected.add('cpu')
        fresh['cr'] = rpm
        return fresh

    def setbyte(self,a,v):
        if self.val(a)!=v:
            self.io.put(a,v)

    def program(self,seq):
        for base,vals in zip((0x72,0x8a),seq):
            for i,v in enumerate(vals):
                self.setbyte(base+i,v)

    def save_profile(self, **record):
        # Every Quiet transition replaces the whole journal. Carry ownership
        # forward only if we found Turbo allowed before disabling it.
        if self.turbo_boot:
            record['restore_turbo_boot'] = self.turbo_boot
        self.io.save(record)

    def restore_turbo(self, data):
        if 'restore_turbo_boot' not in data:
            return
        boot = data['restore_turbo_boot']
        check(data.get('kind') in ('test', 'apply') and data.get('policy') in ('quiet','quiet-stop')
              and type(boot) is str and boot and self.turbo is not None,
              'Invalid or unsupported Turbo recovery record.')
        if boot == self.turbo.boot_id():
            enabled = self.turbo.enabled()
            check(enabled is not None, 'Cannot verify Intel Turbo Boost. Retry recovery.')
            if not enabled:
                self.turbo.set_enabled(True)

    def restore(self):
        data=self.io.saved()
        self.active=self.quiet=None
        self.pending=data is not None
        self.io.verify_gate()
        if not data:
            check(not self.changed,'Lost recovery record. Check cooling.')
            self.notice='No DragonBreath changes to restore.'
            return
        self.verify()
        if data['kind']=='boost':
            # Only clear the bit DragonBreath set. Preserve other controller flags.
            self.setbyte(BOOST,self.val(BOOST)&127)
            check(not self.val(BOOST)&128,'Boost still active.')
        else:
            previous=(CPU,GPU)
            if data['kind']=='calibrate':
                intended=calibration_curve(data['speed'])
                if 'previous' in data:
                    previous=calibration_curve(data['previous'])
                    check(CAL_STEPS.index(data['speed'])==CAL_STEPS.index(data['previous'])+1,
                          'Invalid calibration recovery sequence.')
                else:
                    check(data['speed']==CAL_STEPS[0],'Invalid calibration baseline.')
            elif 'previous_cpu' in data:
                check(data['kind'] in ('test','apply') and tuple(data['gpu'])==GPU,
                      'Unexpected Quiet recovery record.')
                intended=(quiet_record(data['cpu']),GPU)
                previous=(quiet_record(data['previous_cpu']),GPU)
            else:
                intended=curves(data['cpu'],data['gpu'])
            check(self.val(MODE) in (AUTO,ADV),'Unexpected fan mode. External changes detected.')
            self.setbyte(MODE,AUTO)
            check(self.val(MODE)==AUTO,'Automatic mode not confirmed.')
            for row,a,b,c in zip(self.tables(),(CPU,GPU),intended,previous):
                check(all(x in (y,z,w) for x,y,z,w in zip(row,a,b,c)),
                      'Automatic selected. External curve change detected. Check settings.')
            self.program((CPU,GPU))
            check(self.tables()==(CPU,GPU) and self.val(MODE)==AUTO,'Restore verification failed.')
        self.io.verify_gate()
        # Only allow boost again after the original fan settings are verified.
        # A failed restore keeps the record for gl63-fans-restore.
        self.restore_turbo(data)
        if not self.changed and data.get('preset'):
            # Fresh helper recovering a previously interrupted fixed preset.
            self.trials.invalidate(data['preset'])
        self.io.save(None)
        self.turbo_boot = None
        self.turbo_requested = False
        self.changed=self.pending=False
        self.notice='Original settings restored and verified.'

    def start(self,cmd):
        check(not self.active and not self.pending,'Restore original first.')
        self.verify()
        s=self.readings()
        check(self.tables()==(CPU,GPU) and s['mode']==AUTO and not s['boost'],
              'Start in Automatic with original curves and Cooler Boost off.')
        check(10<=s['cpu']<70 and 10<=s['gpu']<65,'Start while both chips are cool and reporting valid temperatures.')
        self.io.verify_gate()
        action=cmd['op']
        policy=cmd.get('policy','fixed')
        check(policy in ('quiet','quiet-stop','fixed'),'Unknown profile policy.')
        preset = cmd.get('preset')
        if preset is not None:
            check(action in ('test','apply') and policy == 'fixed' and
                  type(preset) is str and preset in FIXED_PRESETS, 'Unknown fixed preset.')
        disable = cmd.get('disable_turbo', False)
        check(type(disable) is bool and ('disable_turbo' not in cmd or
              (action in ('apply','test') and policy in ('quiet','quiet-stop'))),
              'Only built-in Quiet can request Intel Turbo Boost control.')
        if action=='calibrate':
            check(set(cmd)=={'op'},'Calibration uses the built-in sequence only.')
            check(s['cpu']<45 and s['gpu']<45,'Calibration requires both chips below 45 °C.')
            self.approved=self.approved_policy=None
            seq=calibration_curve(CAL_STEPS[0])
        elif action=='boost':
            check(policy=='fixed','Boost cannot use Quiet.')
            seq=(CPU,GPU)
        else:
            if policy in ('quiet','quiet-stop'):
                check(quiet_record(cmd['cpu'])==QUIET_CPU and curves(CPU,cmd['gpu'])[1]==GPU,
                      'Quiet requires its built-in CPU and GPU settings.')
                seq=(QUIET_CPU,GPU)
            else:
                seq=curves(cmd['cpu'],cmd['gpu'])
            if preset:
                check(seq == FIXED_PRESETS[preset], 'Preset curves do not match.')
            if action=='apply' and policy=='fixed':
                # Never grant a changed curve permission based on a GUI label.
                tested = seq == self.approved and policy == self.approved_policy
                check(tested or preset in self.trials.passed, 'Test this exact profile first.')
            elif action=='test':
                self.approved=self.approved_policy=None
                self.trials.invalidate(preset)
        quiet=QuietPolicy() if policy=='quiet' else None
        effective=seq
        if policy=='quiet-stop':
            if action=='test':
                check(s['cpu']<START_TEMP and s['gpu']<45,
                      'Test fan stop below 46 °C CPU and 45 °C GPU.')
            quiet=FanStopPolicy(action=='test')
            # Begin with the original idle table. All later transitions have
            # both their old and new values recorded before the first write.
            effective=(CPU,GPU)
        elif quiet:
            effective=(quiet_curve(quiet.update(s['cpu'],self.now())),GPU)
        self.turbo_boot = None
        if disable:
            enabled = self.turbo.enabled() if self.turbo else None
            check(enabled is not None, 'Intel Turbo Boost unavailable. Uncheck Disable Turbo Boost to use Quiet.')
            if enabled:
                self.turbo_boot = self.turbo.boot_id()
        self.calibration=None
        if action=='calibrate':
            self.io.save(dict(kind=action,speed=CAL_STEPS[0]))
        else:
            fields = {'preset':preset} if preset else {}
            self.save_profile(kind=action,cpu=effective[0],gpu=effective[1],policy=policy,**fields)
        self.changed=True
        self.pending=True
        try:
            if self.turbo_boot:
                self.turbo.set_enabled(False)
            self.turbo_requested = disable
            if action=='boost':
                self.setbyte(BOOST,self.val(BOOST)|128)
            else:
                self.program(effective)
                check(self.tables()==effective,'Curve readback failed.')
                self.setbyte(MODE,ADV)
            self.corrected.clear()
            self.preset=preset
            self.active=action
            self.trial_hot=False
            self.seq=seq
            self.effective=effective
            self.quiet=quiet
            self.policy=policy
            self.t0=self.now()
            self.trial_last=self.t0
            if action=='calibrate':
                self.calibration=Calibration(self.t0)
            self.last=[self.t0,self.t0]
            self.pending=False
            self.notice=''
        except Exception:
            self.restore()
            raise

    def adjust_quiet(self,s,now):
        # Keep the original fallback deadline if a fast release loses
        # eligibility between sampling and committing the new table.
        fallback = self.quiet.deadlines.copy()
        target=quiet_curve(self.quiet.update(s['cpu'],now))
        old=self.effective[0]
        if target==old:
            return
        self.verify()
        check(self.val(MODE)==ADV and not self.val(BOOST)&128 and self.tables()==self.effective,
              'Controller settings changed during Quiet.')
        # Persist both sides before changing the first byte. A loss of power
        # can leave either value at any modified step, including during restore.
        self.save_profile(kind=self.active,previous_cpu=old,cpu=target,gpu=GPU,policy=self.policy)
        if self.policy=='quiet-stop' and old[0]==0:
            readings=self.transition_readings(s)
            check(not temperature_fault(readings) and self.now()-now<=3,
                  'Telemetry changed before fan start.')
            if self.active=='test':
                check(readings['cr']==0 and readings['cpu']<START_TEMP and target[0]==QUIET_IDLE,
                      'CPU fan no longer at rest. Retry at idle.')
            elif s['cpu'] <= CPU_T[0] and readings['cpu'] < START_TEMP:
                # The last sample fell out of band during the recovery save.
                # No curve byte has changed. Require a fresh full interval.
                self.quiet.floor = 0
                self.quiet.requested_at = None
                self.quiet.reason = 'Cooled before startup · waiting for 46 °C'
                return
        elif target[0]==0:
            readings=self.transition_readings(s)
            check(self.policy=='quiet-stop' and not temperature_fault(readings)
                  and self.now()-now<=3 and 1400<=readings['cr']<=6500,
                  'Telemetry changed before fan stop.')
            if readings['cpu']>STOP_TEMP:
                self.quiet.floor=old[0]
                self.quiet.confirmed=True
                self.quiet.released=False
                self.quiet.cool_since=None
                self.quiet.reason='Waiting for cooling'
                return
        elif target[0]==QUIET_IDLE:
            readings=self.transition_readings(s)
            check(self.quiet.confirmed and 1400<=readings['cr']<=6500
                  and not temperature_fault(readings) and self.now()-now<=3,
                  'Quiet rotation or telemetry changed before the idle step.')
            limit = FAST_TEMP if self.quiet.fast_release else CPU_T[0]
            if readings['cpu'] > limit:
                # The EC warmed while the recovery record was being saved.
                # Preserve a still-valid normal cooldown, or restart an active
                # thermal hold if the new reading exceeds 50 °C.
                if self.quiet.fast_release or fallback:
                    self.quiet.deadlines = fallback
                    self.quiet.fast_until = None
                    self.quiet.fast_47_until = None
                self.quiet.floor=old[0]
                self.quiet.thermal_floor(readings['cpu'], self.now(), QUIET_IDLE)
                self.quiet.reason='Temperature rose during cooldown'
                if self.policy=='quiet-stop':
                    self.quiet.cool_since = self.quiet.low_since = None
                return
        order=range(len(CPU))
        if target[0]>old[0]:
            order=reversed(order)
        for i in order:
            if old[i]!=target[i]:
                check(self.val(MODE)==ADV and not self.val(BOOST)&128,'Fan mode changed externally.')
                check(self.val(0x72+i)==old[i],'CPU curve changed externally.')
                self.io.put(0x72+i,target[i])
        check(self.tables()==(target,GPU),'Quiet curve readback failed.')
        self.effective=(target,GPU)
        if self.policy == 'quiet-stop':
            if old[0] > QUIET_IDLE and target[0] == QUIET_IDLE:
                # The dwell starts only after successful hardware readback.
                self.quiet.low_since = self.now()
            if old[0] == 0:
                s['quiet_start'] = ('trial' if self.active == 'test' else
                                    'hot' if s['cpu'] > CPU_T[0] else 'early')

    def advance_calibration(self):
        cal=self.calibration
        target=calibration_curve(CAL_STEPS[len(cal.rows)])
        self.verify()
        check(self.tables()==self.effective,'Fan curve changed externally.')
        self.io.save(dict(kind='calibrate',previous=cal.speed,speed=target[0][0]))
        # Recheck after the synchronous recovery record write.
        s=self.readings()
        check(s['mode']==ADV and not s['boost'] and self.tables()==self.effective,
              'Controller settings changed during calibration.')
        check(10<=s['cpu']<50 and 10<=s['gpu']<50 and 1200<=s['cr']<=6000
              and abs(s['cr']-cal.rows[-1]['rpm'])<=0.1*cal.rows[-1]['rpm']
              and self.now()-cal.last<=3,'Idle readings changed before the next step.')
        self.io.put(0x72,target[0][0])
        check(self.tables()==target,'Calibration readback failed.')
        self.effective=target
        cal.advance(self.now())

    def calibration_tick(self,s,now):
        cal=self.calibration
        try:
            if s['mode']!=ADV or s['boost'] or self.tables()!=self.effective:
                reason='Controller settings changed externally.'
            else:
                reason=cal.observe(s,now)
            if not reason and cal.rows and cal.rows[-1]['speed']==cal.speed:
                self.advance_calibration()
        except Exception:
            self.restore()
            raise
        if reason:
            self.restore()
            if len(cal.rows)<len(CAL_STEPS):
                reason=f'Stopped at {cal.speed}%. '+reason
            self.notice=reason+' '+self.notice
            return self.readings()
        return s

    def tick(self):
        s=self.readings()
        action=self.active
        end_reason = None
        fault_sample = None
        if action and action != 'calibrate':
            s['sensor_events'] = []
            self.recheck_temperatures(s, s['sensor_events'])
        if action != 'calibrate':
            self.diagnostics(s)
        now=self.now()
        elapsed=now-self.t0 if action else 0
        duration={'quiet-stop':STOP_TRIAL,'quiet':QUIET_TRIAL}.get(getattr(self,'policy',None),30)
        limit={'test':duration,'boost':60}.get(action)
        if action=='calibrate':
            s=self.calibration_tick(s,now)
        elif action:
            cause=''
            done=limit and elapsed>=limit
            if action=='test' and self.preset:
                if now-self.trial_last>5:
                    cause='Preset validation interrupted.'
                self.trial_last=now
            if action=='boost':
                if not s['boost']:
                    cause='Boost switched off.'
            elif s['mode']!=ADV or s['boost']:
                cause='Fan mode changed externally.'
            elif self.tables()!=self.effective:
                cause='Fan curve changed externally.'
            # Valid heat must not clear Boost or discard higher fan requests.
            # Normal time limits, invalid telemetry and control faults still win.
            verified, fan_fault = self.control_readings(s)
            cause=temperature_fault(s) or cause or fan_fault
            if heat_warning(s) and action=='test':
                self.trial_hot=True
            if not cause:
                for i,(key,temp,threshold) in enumerate((('cr',s['cpu'],50),('gr',s['gpu'],55))):
                    expected=action=='boost' or self.effective[i][0] or temp>threshold
                    if not expected or 400<=verified[key]<=12000:
                        self.last[i]=now
                    elif now-self.last[i]>=8 or done:
                        cause='Expected fan speed missing or implausible.'
            if self.quiet and not cause:
                cause=self.quiet.observe(verified,now,elapsed)
                if done and not cause:
                    cause=self.quiet.trial_error(now)
            if cause or done:
                peak=self.quiet.start_peak if action=='test' and self.policy=='quiet-stop' else None
                if cause and self.quiet:
                    s['quiet_floor'] = self.quiet.floor
                self.restore()
                end_reason = 'controller_fault' if cause else 'completed'
                if cause:
                    fault_sample = s
                    fault_sample['active'] = action
                    fault_sample['sensor_events'].append('Restore after ' + cause)
                    self.trials.invalidate(self.preset)
                    self.approved=self.approved_policy=None
                    self.notice=cause+' '+self.notice
                elif action=='test' and self.trial_hot:
                    end_reason = 'temperature_limit'
                    self.notice='Trial reached high temperatures. Automatic restored. Retest at idle.'
                elif action=='test':
                    self.approved=self.seq
                    self.approved_policy=self.policy
                    self.notice='Trial complete. Automatic restored. Check the readings before applying.'
                    if self.preset:
                        try:
                            self.trials.approve(self.preset)
                        except OSError:
                            self.notice='Trial passed. Approval is valid only in this session. Automatic restored.'
                    if peak is not None:
                        self.notice=(f'Cycle verified · sampled startup peak {peak:,} RPM. '
                                     'Automatic restored. Apply only if the start sounded quiet.')
                s=self.readings()
            elif self.quiet:
                previous_floor = self.quiet.floor
                try:
                    self.adjust_quiet(s,now)
                except Exception as error:
                    self.approved=self.approved_policy=None
                    self.restore()
                    if isinstance(error, ValueError):
                        s.update(active=action, quiet_floor=previous_floor)
                        s['sensor_events'].append('Restore after Quiet transition check failed.')
                        raise TransitionFault(str(error), s) from error
                    raise
        if self.calibration:
            s['calibration']=self.calibration.status(now,self.active=='calibrate')
        if self.quiet:
            s.update(quiet_floor=self.quiet.floor,quiet_reason=self.quiet.reason)
        s['warning']=heat_warning(s) if self.active and not temperature_fault(s) else ''
        if self.turbo:
            s['turbo_enabled'] = self.turbo.enabled()
            if self.quiet and self.turbo_requested and s['turbo_enabled'] is not False:
                # Never fight a power manager or drop cooling over a power setting.
                if self.turbo_boot and s['turbo_enabled'] is True:
                    record = dict(self.io.saved())
                    record.pop('restore_turbo_boot', None)
                    self.io.save(record)
                    self.turbo_boot = None
                s['warning'] = s['warning'] or 'Turbo Boost changed or unavailable. Quiet fan control is still active.'
        if fault_sample:
            s['fault_sample'] = fault_sample
        if end_reason:
            s['end_reason'] = end_reason
        s['validated'] = sorted(self.trials.passed)
        s.update(active=self.active or '',remaining=max(0,math.ceil(limit-elapsed)) if limit and self.active else 0,
                 pending=self.pending,notice=self.notice,approved=self.approved,approved_policy=self.approved_policy,
                 original=self.tables()==(CPU,GPU) if not self.active else False)
        return s

    def request(self,cmd,control):
        op=cmd['op']
        if op!='read':
            check(control,'Read-only session.')
            if op=='restore':
                was_applied=self.active=='apply' and self.changed
                self.restore()
                result=self.tick()
                result['restored_application']=was_applied
                return result
            elif op in ('test','boost','apply','calibrate'):
                self.start(cmd)
            else:
                raise ValueError('Unknown command.')
        return self.tick()

def serve(c,control):
    # The GUI polls. Never hold a custom mode if its pipe closes or it stalls.
    os.set_blocking(1,False)
    last=clock()
    buf=b''
    try:
        while True:
            if not select.select([0],[],[],4)[0] or clock()-last>5:
                return
            data=os.read(0,1024)
            if not data:
                return
            buf+=data
            check(len(buf)<=2048,'Too much input.')
            while b'\n' in buf:
                raw,buf=buf.split(b'\n',1)
                check(clock()-last<=5,'GUI timed out.')
                last=clock()
                try:
                    cmd=json.loads(raw)
                    if cmd['op']=='monitor':
                        # One-way privilege reduction. Only undo this session's changes.
                        if c.changed:
                            c.restore()
                        check(not c.pending, 'Resolve the interrupted session before hiding.')
                        control=False
                        c.approved=c.approved_policy=None
                        c.notice=''
                        result=c.tick()
                        result['monitor_ready']=True
                    else:
                        result=c.request(cmd,control)
                except (ValueError,TypeError,KeyError) as err:
                    if c.changed:
                        c.restore()
                    result=c.tick()
                    result['notice']=str(err)
                    result['end_reason']='controller_fault'
                    if isinstance(err, TransitionFault):
                        result['fault_sample'] = err.sample
                if c.power is not None:
                    result['watts'] = c.power.read(c.now())
                msg=json.dumps(result).encode()+b'\n'
                check(os.write(1,msg)==len(msg),'GUI unavailable.')
    finally:
        if c.changed:
            c.restore()

def main(arg):
    check(arg in ('monitor','control','restore'),'Choose monitor, control or restore.')
    check(os.geteuid()==0,'Use the desktop launcher.')
    # Raise outside critical EC operations by setting a shutdown flag via stdin EOF.
    def stop(*unused):
        with contextlib.suppress(OSError):
            os.close(0)
    for sig in (signal.SIGTERM,signal.SIGHUP,signal.SIGINT):
        signal.signal(sig,stop)
    c=Controller(Hardware(), power=PackagePower() if arg != 'restore' else None,
                 turbo=IntelTurbo(), trials=PresetTrials(STATE))
    if arg=='restore':
        c.restore()
        print(c.notice)
    else:
        serve(c,arg=='control')

if __name__=='__main__':
    try:
        main(sys.argv[1] if len(sys.argv)==2 else '')
    except Exception as e:
        print(str(e),file=sys.stderr)
        sys.exit(1)
