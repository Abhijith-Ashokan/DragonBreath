"""Inject GL63 sensor glitches into a simulated helper. Never open a device."""
import csv
import errno
import io
import json
import tempfile
import unittest
from unittest.mock import patch

import controller as core
from demo import Dummy
from desktop.diagnostics import checked, csv_text
from desktop.run_stats import RunHistory
from tests.test_fan_stop import command

# Tachometer periods corresponding to 1,350, 1,904 and 1,859 RPM.
LOW, OK, IDLE = 354, 251, 257


class Glitches(Dummy):
    def __init__(self):
        super().__init__()
        self.pending = {}
        self.reads = []

    def get(self, address, n=1):
        self.reads.append(address)
        if self.pending.get(address):
            value = self.pending[address].pop(0)
            if isinstance(value, OSError):
                raise value
            return value.to_bytes(n, 'big')
        return super().get(address, n)


class SensorChecks(unittest.TestCase):
    def running(self, policy='quiet-stop'):
        self.ec = Glitches()
        self.now = 0
        self.c = core.Controller(self.ec, lambda: self.now)
        self.c.request(command('apply', policy), True)
        self.ec.mem[0x68] = 47
        for _ in range(14):
            self.ec.rpm(0xcc, self.ec.mem[0x72]*60)
            state = self.poll()
        self.assertTrue(self.c.quiet.confirmed)
        self.assertEqual(state['quiet_floor'], 31)
        self.ec.log.clear()
        self.ec.reads.clear()

    def poll(self):
        self.now += 1
        return self.c.tick()

    def restored(self, reply):
        self.assertEqual(reply['end_reason'], 'controller_fault')
        self.assertFalse(reply['active'])
        self.assertTrue(reply['original'])
        self.assertEqual(self.ec.mem[core.MODE], core.AUTO)
        self.assertIsNone(self.ec.saved())
        self.assertEqual(self.c.tables(), (core.CPU, core.GPU))
        self.assertIn('fault_sample', reply)

    def test_etime_recovers_and_stops_after_three_attempts(self):
        hw = object.__new__(core.Hardware)
        hw.fd = 999
        timeout = OSError(errno.ETIME, 'timeout')
        for side_effect in ([timeout, timeout, b'Y'], [timeout]*3):
            with patch.object(core.os, 'pread', side_effect=side_effect) as read, \
                    patch.object(core.time, 'sleep') as sleep:
                if isinstance(side_effect[-1], bytes):
                    self.assertEqual(hw.get(0x68), b'Y')
                else:
                    with self.assertRaises(OSError):
                        hw.get(0x68)
                self.assertEqual(read.call_count, 3)
                self.assertEqual(sleep.call_count, 2)

    def test_bad_first_rpm_is_preserved_but_does_not_stop_quiet(self):
        for policy in ('quiet-stop', 'quiet'):
            for first in (LOW, 0, 1, 73):
                self.running(policy)
                self.ec.pending[0xcc] = [first, OK, OK]
                result = self.poll()
                self.assertEqual(result['cr'], core.fan_rpm(first))
                self.assertEqual(checked(result['cpu_periods']), (1904,'replaced'))
                self.assertEqual(result['quiet_floor'], 31)
                self.assertEqual(result['active'], 'apply')
                self.assertFalse(self.ec.log)
                self.assertEqual(self.ec.reads.count(0xcc), 3)

    def test_bad_second_read_can_be_outvoted(self):
        self.running()
        self.ec.pending[0xcc] = [OK, 0, OK]
        result = self.poll()
        self.assertEqual(checked(result['cpu_periods']), (1904, 'matched'))
        self.assertEqual(result['active'], 'apply')

    def test_good_first_rpm_cannot_mask_stall_or_overspeed(self):
        for policy in ('quiet-stop', 'quiet'):
            for bad in (0, LOW, 73):
                self.running(policy)
                self.ec.pending[0xcc] = [OK, bad, bad]
                reply = self.poll()
                self.restored(reply)
                self.assertIn('unexpected CPU speed', reply['notice'])

    def test_boundary_forces_third_read_in_both_directions(self):
        for readings, active in (([343,337,337],True), ([337,343,343],False)):
            self.running()
            self.ec.pending[0xcc] = readings.copy()
            reply = self.poll()
            self.assertEqual(bool(reply['active']), active)
            self.assertEqual(reply.get('fault_sample', reply)['cpu_periods'], readings)
        for a,b in [(399,401), (1399,1400), (1599,1600), (6500,6501), (12000,12001)]:
            self.assertTrue(core.agree(a,b))
            self.assertFalse(core.same_band(a,b))

    def test_no_consensus_or_unavailable_restores(self):
        for chip in (0xcc,0xca):
            for values in ([OK,LOW,0], [OK,OSError(),OSError()], [1,1]):
                self.running()
                self.ec.pending[chip] = values
                self.restored(self.poll())

    def test_repeated_conflicts_restore_and_clean_poll_resets_counter(self):
        self.running()
        for values in ([0,OK,OK], [OK,OK], [0,OK,OK]):
            self.ec.pending[0xcc] = values
            self.assertEqual(self.poll()['active'], 'apply')
        self.ec.pending[0xcc] = [0,OK,OK]
        self.restored(self.poll())

    def test_valid_hot_read_is_never_smoothed(self):
        self.running()
        self.ec.mem[0x68] = 86
        self.ec.mem[0x80] = 77
        reply = self.poll()
        self.assertTrue(reply['warning'])
        self.assertEqual(reply['quiet_floor'], 75)
        for address in (0x68,0x80):
            self.assertEqual(self.ec.reads.count(address), 1)

    def test_temperature_recovers_same_poll_and_keeps_hotter_value(self):
        self.running()
        self.ec.pending = {0x80:[0,38,39], 0x68:[255,81,39]}
        reply = self.poll()
        self.assertEqual((reply['cpu'],reply['gpu']), (81,39))
        self.assertEqual(reply['quiet_floor'], 68)
        self.assertTrue(reply['warning'])
        self.assertIn('GPU temperature recheck 0/38/39',reply['sensor_events'])

    def test_persistent_or_incomplete_invalid_temperature_restores(self):
        for address in (0x68,0x80):
            for values in ([0,0,38], [255,37,255], [0,38,OSError()]):
                self.running()
                self.ec.pending[address] = values
                reply = self.poll()
                self.restored(reply)
                self.assertIn('Temperature reading invalid', reply['notice'])

    def test_transition_rechecks_after_journalling(self):
        self.running()
        self.ec.mem[0x68] = 58
        self.assertEqual(self.poll()['quiet_floor'], 47)
        self.ec.mem[0x68] = 40
        for _ in range(5):
            self.assertEqual(self.poll()['quiet_floor'], 47)
        self.ec.pending = {0xcc:[OK,OK,LOW,OK,OK], 0x80:[38,0,38,38]}
        reply = self.poll()
        self.assertEqual(reply['quiet_floor'], 31)
        self.assertIn('CPU transition periods 354/251/251', reply['sensor_events'])
        self.assertIn('GPU temperature recheck 0/38/38', reply['sensor_events'])

    def test_record_recovery_and_terminal_fault_in_csv(self):
        self.running()
        with tempfile.TemporaryDirectory() as root:
            runs = RunHistory(root)
            self.ec.pending = {0xcc:[LOW,OK,OK], 0x80:[0,38,38]}
            runs.update(self.poll(), 'Quiet')
            runs.update(self.poll(), 'Quiet')
            self.ec.pending = {0xcc:[OK,LOW,LOW]}
            reply = json.loads(json.dumps(self.poll()))
            self.restored(reply)
            runs.update(reply, 'Quiet')
            run = RunHistory(root).completed[0]
            rows = list(csv.DictReader(io.StringIO(csv_text(run))))
            self.assertEqual(len(rows), 3)
            self.assertIn('GPU temperature recheck 0/38/38', rows[0]['events'])
            self.assertEqual(rows[0]['cpu_raw_rpm'], '1350')
            self.assertEqual(rows[0]['cpu_checked_rpm'], '1904')
            self.assertEqual(rows[2]['cpu_checked_rpm'], '1350')
            self.assertIn('unexpected CPU speed 1350', rows[2]['events'])
            self.assertEqual(rows[2]['end_reason'], 'controller_fault')

    def test_controller_pipe_reports_failed_transition_before_automatic(self):
        self.running()
        self.ec.mem[0x68] = 58
        self.poll()
        self.ec.mem[0x68] = 40
        for _ in range(5):
            self.poll()
        self.now += 1
        self.ec.pending = {0xcc:[OK,OK,OK,LOW,0]}
        messages = []

        def send(fd, data):
            messages.append(json.loads(data))
            return len(data)

        with patch.object(core.select, 'select', return_value=([0],[],[])), \
                patch.object(core.os, 'set_blocking'), \
                patch.object(core.os, 'read', side_effect=[b'{"op":"read"}\n', b'']), \
                patch.object(core.os, 'write', send):
            core.serve(self.c, True)
        reply, = messages
        self.restored(reply)
        self.assertIn('CPU transition periods 251/354/0',reply['fault_sample']['sensor_events'])
        self.assertIn('Restore after CPU RPM unconfirmed before Quiet change.',
                      reply['fault_sample']['sensor_events'])
        self.assertEqual(reply['fault_sample']['quiet_floor'], 47)
        self.assertNotIn((0x72,31), self.ec.log)

    def test_one_failed_extra_read_does_not_discard_matching_pair(self):
        self.running()
        self.ec.pending[0xcc] = [OK, OSError(), OK]
        result = self.poll()
        self.assertEqual(result['cpu_periods'], [OK,OK])
        self.assertEqual(result['active'], 'apply')
        self.assertEqual(self.ec.reads.count(0xcc),3)

    def test_idle_gpu_can_coast_to_zero(self):
        self.running()
        for rpm in (1859, 800, 399, 300, 75, 0):
            self.ec.rpm(0xca, rpm)
            state = self.poll()
            self.assertEqual(state['active'], 'apply', state['notice'])
            self.assertEqual(checked(state['gpu_periods']), (state['gr'], 'matched'))
        self.assertFalse(self.ec.log)

    def test_cpu_coasts_after_quiet_releases_floor(self):
        self.running()
        self.ec.mem[0x68] = 38
        for _ in range(70):
            if self.poll()['quiet_floor'] == 0:
                break
        self.assertEqual(self.c.quiet.floor, 0)
        self.ec.log.clear()
        for rpm in (1500, 900, 300, 100, 0):
            self.ec.rpm(0xcc, rpm)
            state = self.poll()
            self.assertEqual(state['active'], 'apply', state['notice'])
            self.assertEqual(state['quiet_floor'], 0)
        self.assertFalse(self.ec.log)

    def test_coasting_rpm_is_insufficient_for_confirmed_quiet_rotation(self):
        for policy in ('quiet-stop', 'quiet'):
            self.running(policy)
            self.ec.rpm(0xcc, 300)
            result = self.poll()
            self.restored(result)
            self.assertIn('unexpected CPU speed 300 RPM', result['notice'])

    def test_low_speed_on_required_gpu_never_resets_watchdog(self):
        self.running()
        self.ec.mem[0x80] = 60
        self.ec.rpm(0xca, 300)
        for _ in range(7):
            self.assertEqual(self.poll()['active'], 'apply')
        result = self.poll()
        self.restored(result)
        self.assertIn('Expected fan speed missing', result['notice'])

    def test_coasting_needs_two_readings_on_same_side_of_cutoff(self):
        self.assertEqual(checked([1593,1593]), (300, 'matched'))
        self.assertEqual(checked([0,1593]), (None, 'disputed'))
        self.assertEqual(checked([1196,1195]), (None, 'disputed'))
        self.assertEqual(checked([1196,1195,1195]), (400,'replaced'))
        self.assertEqual(checked([39,39]), (None,'disputed'))
