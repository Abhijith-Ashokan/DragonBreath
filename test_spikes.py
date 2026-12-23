"""Quiet must not turn a single firmware step into a long software hold."""
import unittest

import controller as core
from demo import Dummy


class SpikeTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.io = Dummy()
        self.ctrl = core.Controller(self.io, lambda: self.now)
        self.ctrl.request(dict(op='apply', policy='quiet-stop',
                               cpu=core.QUIET_CPU, gpu=core.GPU), True)

    def poll(self, temp, delta=1, rpm=None):
        self.now += delta
        self.io.mem[0x68] = temp
        step = sum(temp > point for point in core.CPU_T)
        speed = self.io.mem[0x72+step]
        self.io.rpm(0xcc, speed*60 if rpm is None else rpm)
        return self.ctrl.tick()

    def test_isolated_burst_at_rest(self):
        self.assertEqual(self.poll(36)['cr'], 0)
        burst = self.poll(52)
        self.assertEqual(burst['quiet_floor'], 31)
        self.assertGreater(burst['cr'], 2300)  # 40% EC step is available.
        self.assertEqual(self.ctrl.tables(), (core.QUIET_CPU, core.GPU))
        for _ in range(60):
            cold = self.poll(36)
            self.assertEqual(cold['quiet_floor'], 31)
            self.assertTrue(1800 <= cold['cr'] <= 1900)
        self.assertEqual(self.poll(36)['quiet_floor'], 0)
        self.assertEqual(self.poll(36)['cr'], 0)
        self.assertEqual([v for a,v in self.io.log if a==0x72], [31,0])

    def test_two_samples_during_running_do_not_write(self):
        self.poll(46)
        for _ in range(8):
            self.poll(42)
        before = list(self.io.log)
        for temp in (51,57,36,36,36,36,36,52,36):
            self.assertEqual(self.poll(temp)['quiet_floor'],31)
        self.assertEqual(self.io.log,before)

    def test_repeated_bursts_use_standard_hold(self):
        for temp in (52,39,51,39):
            self.assertEqual(self.poll(temp)['quiet_floor'],31)
        self.assertEqual(self.poll(57)['quiet_floor'],40)
        for _ in range(30):
            self.assertEqual(self.poll(39)['quiet_floor'],40)
        self.assertEqual(self.poll(39)['quiet_floor'],31)

    def test_isolated_return_does_not_restart_timer(self):
        for _ in range(3):
            self.poll(52)
        for _ in range(20):
            self.poll(36)
        self.assertEqual(self.poll(52)['quiet_floor'],40)
        self.assertIn('9 s left',self.poll(36)['quiet_reason'])
        for _ in range(8):
            self.assertEqual(self.poll(36)['quiet_floor'],40)
        self.assertEqual(self.poll(36)['quiet_floor'],31)

    def test_warm_sample_at_expiry_no_negative_countdown(self):
        for _ in range(3):
            self.poll(52)
        for _ in range(30):
            self.poll(36)
        for _ in range(2):
            last = self.poll(52)
            self.assertEqual(last['quiet_floor'], 40)
            self.assertNotIn('s left', last['quiet_reason'])
        self.assertEqual(self.poll(36)['quiet_floor'], 31)

    def test_close_reads_are_not_separate_seconds_of_heat(self):
        for _ in range(12):
            self.assertEqual(self.poll(52,0.05)['quiet_floor'],31)
        self.assertEqual(self.poll(36)['quiet_floor'],31)

    def test_first_hot_step_is_immediate_even_at_rest(self):
        self.assertEqual(self.poll(58)['quiet_floor'],47)
        self.assertEqual(self.poll(86)['quiet_floor'],75)
        self.assertTrue(self.poll(80)['warning'])

    def test_bad_temperature_during_burst_stops_control(self):
        self.poll(52)
        self.assertFalse(self.poll(255)['active'])
        self.assertEqual(self.ctrl.tables(), (core.CPU,core.GPU))

    def test_no_rotation_after_burst_restores(self):
        self.poll(52,rpm=0)
        for _ in range(5):
            last = self.poll(36,rpm=0)
        self.assertIn('did not start',last['notice'])
        self.assertEqual(last['mode'], core.AUTO)

    def test_existing_start_and_stop_conditions(self):
        for _ in range(20):
            self.assertEqual(self.poll(45)['quiet_floor'],0)
        self.assertEqual(self.poll(46)['quiet_floor'],31)
        for _ in range(70):
            self.poll(43)
        self.poll(52)
        for _ in range(30):
            self.assertEqual(self.poll(41)['quiet_floor'],31)
        self.assertEqual(self.poll(41)['quiet_floor'],0)

    def test_running_continuous_quiet(self):
        self.ctrl.restore()
        self.ctrl.request(dict(op='apply', policy='quiet',
                               cpu=core.QUIET_CPU, gpu=core.GPU), True)
        for _ in range(6):
            self.poll(38)
        before = list(self.io.log)
        for temp in (52,36,36):
            self.assertEqual(self.poll(temp)['quiet_floor'],31)
        self.assertEqual(self.io.log,before)
