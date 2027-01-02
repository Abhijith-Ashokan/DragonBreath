"""GL63 EC access, byte allowlist, write verification and Intel controls."""
import errno
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time

from .profiles import CAL_STEPS, CPU, CPU_T, FW, GPU, GPU_T, check

AUTO, ADV = 0x0c, 0x8c
MODE, BOOST = 0xf4, 0x98
PARAM = Path('/sys/module/ec_sys/parameters/write_support')
DEVICE = '/sys/kernel/debug/ec/ec0/io'
STATE = Path('/var/lib/gl63-fans')
# Only these bytes may ever be changed. Preserve all unrelated boost flags.
ALLOW = {MODE, BOOST, *range(0x72, 0x79), *range(0x8a, 0x91)}


# Dedicated, fixed-value operation. Never part of the generic curve allowlist.
FIRST_MARGIN = 0x7a
CPU_MARGINS = (10, 8, 8, 8, 8, 8)
GPU_MARGINS = (10, 7, 7, 7, 7, 7)
EARLY_MARGIN = 7
MARGIN_KIND = 'quiet43-v1'


def check_machine():
    for key, expected in [('product_name', 'GL63 8RC'), ('board_name', 'MS-16P6')]:
        check((Path('/sys/class/dmi/id')/key).read_text().strip() == expected,
              'This edition requires the MSI GL63 8RC, board MS-16P6.')


class Hardware:
    def __init__(self):
        check_machine()
        os.umask(0o077)
        STATE.mkdir(mode=0o700, exist_ok=True)
        self.lock = (STATE/'lock').open('a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another DragonBreath session is running. Close it first.')
        if not PARAM.exists():
            subprocess.run(['/usr/sbin/modprobe', 'ec_sys', 'write_support=0'],
                           check=True, timeout=8, stdin=subprocess.DEVNULL)
        self.fd = os.open(DEVICE, os.O_RDONLY)
        self.marker = STATE/'restore.json'
        check(not any((STATE/name).exists() for name in
                      ('margin-probe-v1.json', 'cooling-trial-v1.json')),
              'Unresolved standalone fan trial. Recover it with its original tool first.')

    def get_once(self, addr, n=1):
        data = os.pread(self.fd, n, addr)
        if len(data) != n:
            raise OSError(errno.EIO, 'Incomplete controller read.')
        return data

    def get(self, addr, n=1):
        # Bound retries to reads. Never replay a command or a failed write.
        for attempt in range(3):
            try:
                return self.get_once(addr, n)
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

    def save(self, data):
        if data is None:
            self.marker.unlink(missing_ok=True)
        else:
            temp = self.marker.with_suffix('.tmp')
            with temp.open('w') as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            temp.replace(self.marker)
        d = os.open(STATE, os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)

    def put(self, addr, value):
        check(addr in ALLOW, 'Address denied.')
        self._write_byte(addr, value)

    def put_margin(self, restoring):
        record = self.saved()
        check(type(restoring) is bool and record and record.get('kind') == MARGIN_KIND
              and record.get('policy') == 'quiet', 'Missing Quiet return journal.')
        old, new = (EARLY_MARGIN, CPU_MARGINS[0]) if restoring else (CPU_MARGINS[0], EARLY_MARGIN)
        check(self.get(FIRST_MARGIN) == bytes([old]), 'CPU return margin changed before write.')
        self._write_byte(FIRST_MARGIN, new)

    def _write_byte(self, addr, value):
        # Temporarily open the kernel write gate for this single byte.
        # An existing read-only debugfs node requires root DAC override.
        self.verify_gate()
        try:
            PARAM.write_text('1')
            fd = os.open(DEVICE, os.O_WRONLY)
            try:
                check(os.pwrite(fd, bytes([value]), addr) == 1, 'Incomplete controller write.')
            finally:
                os.close(fd)
        finally:
            PARAM.write_text('0')
        check(PARAM.read_text().strip() == 'N', 'Could not disable EC writes.')
        check(self.get(addr) == bytes([value]), 'Controller did not confirm the change.')


class Board:
    """Verified table operations shared by a live controller and recovery."""
    def __init__(self, io):
        self.io = io

    def val(self, addr):
        return self.io.get(addr)[0]

    def verify(self):
        check(self.io.get(0xa0, 12) == FW, 'EC firmware must be 16P6EMS1.104.')
        check(tuple(self.io.get(0x6a, 6)) == CPU_T and tuple(self.io.get(0x82, 6)) == GPU_T,
              'Temperature thresholds differ from the GL63 profile.')

    def verify_margins(self, early=False):
        first = EARLY_MARGIN if early else CPU_MARGINS[0]
        check(self.val(BOOST) == 6 and
              tuple(self.io.get(FIRST_MARGIN, 6)) == (first, *CPU_MARGINS[1:]) and
              tuple(self.io.get(0x92, 6)) == GPU_MARGINS,
              'Unexpected flags or fan return margins. Check the controller.')

    def change_margin(self, *, restoring):
        self.verify()
        self.verify_margins(early=restoring)
        self.io.verify_gate()
        check(self.val(MODE) in ((ADV, AUTO) if restoring else (ADV,)),
              'Unexpected mode during Quiet return change.')
        self.io.put_margin(restoring)
        self.io.verify_gate()
        self.verify_margins(early=not restoring)

    def tables(self):
        return tuple(self.io.get(0x72, 7)), tuple(self.io.get(0x8a, 7))

    def setbyte(self, a, v):
        if self.val(a) != v:
            self.io.put(a, v)

    def program(self, seq):
        for base, vals in zip((0x72, 0x8a), seq):
            for i, v in enumerate(vals):
                self.setbyte(base+i, v)


    def update_quiet(self, old, target):
        # Raise higher temperature steps first, lower cooler steps first.
        order = range(len(CPU))
        if target[0] > old[0]:
            order = reversed(order)
        for index in order:
            if old[index] == target[index]:
                continue
            check(self.val(MODE) == ADV and not self.val(BOOST) & 128,
                  'Fan mode changed externally.')
            check(self.val(0x72 + index) == old[index], 'CPU curve changed externally.')
            self.io.put(0x72 + index, target[index])
        check(self.tables() == (target, GPU), 'Quiet curve readback failed.')

    def update_pair(self, old, target):
        # Apply increases before decreases and preserve monotonic intermediate rows.
        for raising in (True, False):
            for base, before, after in zip((0x72, 0x8a), old, target):
                for i in (range(6, -1, -1) if raising else range(7)):
                    if after[i] == before[i] or (after[i] > before[i]) != raising:
                        continue
                    check(self.val(MODE) == ADV and not self.val(BOOST) & 128
                          and self.val(base+i) == before[i], 'Controller changed during update.')
                    self.io.put(base+i, after[i])
        check(self.tables() == target, 'Curve readback failed.')

    def write_calibration_step(self, speed):
        check(type(speed) is int and speed in CAL_STEPS, 'Invalid calibration step.')
        self.io.put(0x72, speed)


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
