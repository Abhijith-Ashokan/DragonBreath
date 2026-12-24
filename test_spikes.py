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

    def test_mild_start_uses_elapsed_time_across_entire_band(self):
        for temp,delta,countdown in [(46,1,3),(50,1,2),(49,1,1),(46,.75,1)]:
            s = self.poll(temp,delta)
            self.assertEqual(s['quiet_floor'],0)
            self.assertNotIn('quiet_start',s)
            self.assertIn(f'start in {countdown} s',s['quiet_reason'])
        s = self.poll(50,.25)
        self.assertEqual((s['quiet_start'],s['quiet_floor']),('early',31))
        self.assertNotIn('quiet_start',self.poll(48))
        self.assertEqual([v for a,v in self.io.log if a==0x72],[31])

    def test_short_rises_cancel_without_writes_or_accumulation(self):
        before = list(self.io.log)
        for temp in (48,49,50,45,46,46,46,38)*10:
            s = self.poll(temp)
            self.assertEqual(s['quiet_floor'],0)
            self.assertNotIn('quiet_start',s)
        self.assertEqual(self.io.log,before)
        self.assertEqual(self.hold(50,4)['quiet_start'],'early')

    def test_hot_reading_bypasses_delay_and_starts_its_own_timer(self):
        self.hold(48,2)
        s = self.poll(51)
        self.assertEqual((s['quiet_start'],s['quiet_floor']),('hot',31))
        self.assertEqual(self.hold(57,4)['quiet_floor'],31)
        self.assertEqual(self.poll(57)['quiet_floor'],40)

    def test_pending_start_does_not_delay_higher_steps(self):
        self.hold(46,2)
        s = self.poll(65)
        self.assertEqual((s['quiet_start'],s['quiet_floor']),('hot',54))
        self.assertEqual(self.poll(86)['quiet_floor'],75)

    def test_cooling_during_start_save_cancels_and_rearms(self):
        from unittest.mock import patch
        self.hold(46,3)
        before = list(self.io.log)
        save = self.io.save
        def cool(record):
            save(record)
            self.io.mem[0x68] = 45
        with patch.object(self.io,'save',cool):
            s = self.poll(46)
        self.assertEqual(s['quiet_floor'],0)
        self.assertNotIn('quiet_start',s)
        self.assertEqual(self.io.log,before)
        self.assertEqual(self.hold(47,3)['quiet_floor'],0)
        self.assertEqual(self.poll(47)['quiet_start'],'early')

    def test_pending_timer_does_not_carry_across_sessions(self):
        self.hold(50,3)
        self.assertTrue(self.ctrl.request(dict(op='restore'),True)['original'])
        self.ctrl.request(dict(op='apply', policy='quiet-stop',
                               cpu=core.QUIET_CPU, gpu=core.GPU),True)
        self.assertEqual(self.hold(46,2)['quiet_floor'],0)
        self.assertEqual(self.poll(46)['quiet_start'],'early')

    def test_missing_telemetry_during_countdown_restores(self):
        self.poll(48)
        state = self.poll(48,3.1)
        self.assertIn('interrupted',state['notice'])
        self.assertEqual(state['mode'],core.AUTO)
        self.assertNotIn((0x72,31),self.io.log)

    def test_invalid_temperature_during_countdown_restores(self):
        self.poll(50)
        self.assertFalse(self.poll(255)['active'])
        self.assertEqual(self.ctrl.tables(),(core.CPU,core.GPU))
        self.assertNotIn((0x72,31),self.io.log)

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
        self.hold(46,4)
        for _ in range(8):
            self.poll(42)
        before = list(self.io.log)
        for temp in (51,57,36,36,36,36,36,52,36):
            self.assertEqual(self.poll(temp)['quiet_floor'],31)
        self.assertEqual(self.io.log,before)

    def hold(self, temp, seconds):
        for _ in range(seconds):
            last = self.poll(temp)
        return last

    def moderate(self):
        self.assertEqual(self.hold(52, 5)['quiet_floor'], 31)
        self.assertEqual(self.poll(52)['quiet_floor'], 40)

    def test_repeated_bursts_never_qualify(self):
        for temp in (52,39,51,39,57,38)*5:
            self.assertEqual(self.poll(temp)['quiet_floor'],31)
        self.assertNotIn((0x72,40), self.io.log)

    def test_fractional_clock_and_first_waking_sample(self):
        self.assertEqual(self.poll(51)['quiet_start'], 'hot')
        for delta in (1, 1, 1, 1, .99):
            self.assertEqual(self.poll(57,delta)['quiet_floor'],31)
        self.assertEqual(self.poll(51,.01)['quiet_floor'],40)

    def test_cool_sample_resets_promotion(self):
        self.hold(52,5)
        self.poll(50)
        self.moderate()

    def test_above_50_resets_both_active_cooldowns(self):
        self.moderate()
        self.hold(48,20)
        self.hold(45,5)
        self.assertEqual(self.poll(51)['quiet_floor'],40)
        self.assertIn('30 s left',self.poll(50)['quiet_reason'])
        self.assertEqual(self.hold(46,5)['quiet_floor'],40)
        self.assertEqual(self.poll(46)['quiet_floor'],31)

    def test_warm_sample_at_expiry_no_negative_countdown(self):
        self.moderate()
        self.hold(48,30)
        for _ in range(2):
            last = self.poll(52)
            self.assertEqual(last['quiet_floor'], 40)
            self.assertNotIn('s left', last['quiet_reason'])
        self.assertEqual(self.hold(50,30)['quiet_floor'],40)
        self.assertEqual(self.poll(50)['quiet_floor'],31)

    def test_fast_timer_can_reset_without_losing_fallback(self):
        for first, last in ((20,5),(25,5),(29,1),(30,0)):
            with self.subTest(first=first):
                self.setUp()
                self.moderate()
                self.hold(48,first)
                for _ in range(last):
                    self.assertEqual(self.poll(38)['quiet_floor'],40)
                self.assertEqual(self.poll(38)['quiet_floor'],31)
        self.setUp()
        self.moderate()
        for temp in ([45]*5+[48])*5:
            self.assertEqual(self.poll(temp)['quiet_floor'],40)
        self.assertEqual(self.poll(48)['quiet_floor'],31)

    def test_rebound_during_fast_release_does_not_lose_fallback(self):
        from unittest.mock import patch
        self.moderate()
        self.hold(48,17)
        self.hold(45,5)
        save=self.io.save
        def warm(record):
            save(record)
            self.io.mem[0x68]=48
        with patch.object(self.io, 'save',warm):
            self.assertEqual(self.poll(45)['quiet_floor'],40)
        self.assertEqual(self.io.mem[0x72],40)
        self.assertIn('7 s left',self.poll(48)['quiet_reason'])
        self.assertEqual(self.hold(48,7)['quiet_floor'],31)

    def test_browsing_spike_returns_directly_to_low(self):
        # Observed EC samples through second 67, then one more cool reading.
        trace = [(40,0,0), (53,0,31), (57,0,31), (58,2008,47),
                 (46,2153,47), (42,2212,47), (40,2265,47),
                 (42,2343,47), (40,2390,47), (40,2400,31)]
        for second,(temp,rpm,expected) in enumerate(trace,59):
            state = self.poll(temp, rpm=rpm)
            self.assertEqual(state['quiet_floor'],expected,second)
            if 63 <= second <= 67:
                self.assertIn(f'≤46 °C for {68-second} s',state['quiet_reason'])
        self.assertEqual(self.ctrl.tables(),(core.QUIET_CPU,core.GPU))
        self.assertEqual([v for a,v in self.io.log if a==0x72],[31,47,31])
        self.assertEqual(self.hold(40,5)['quiet_floor'],31)
        self.moderate()

    def test_moderate_cooldown_needs_five_elapsed_seconds(self):
        self.moderate()
        self.assertIn('5 s more', self.poll(46)['quiet_reason'])
        self.hold(45,4)
        self.assertEqual(self.poll(46,.99)['quiet_floor'],40)
        self.assertEqual(self.poll(46,.01)['quiet_floor'],31)

    def test_moderate_cooldown_at_exact_limit_can_reheat(self):
        self.moderate()
        self.hold(46,5)
        self.assertEqual(self.poll(47)['quiet_floor'],40)
        self.assertEqual(self.hold(46,5)['quiet_floor'],40)
        self.assertEqual(self.poll(58)['quiet_floor'],47)

    def test_moderate_release_still_requires_full_cool_interval(self):
        self.hold(46,65)
        self.moderate()
        self.assertEqual(self.hold(40,6)['quiet_floor'],31)
        self.assertEqual(self.hold(40,9)['quiet_floor'],31)
        self.assertEqual(self.hold(40,15)['quiet_floor'],31)
        self.assertEqual(self.poll(40)['quiet_floor'],0)

    def test_hot_cooldown_needs_five_elapsed_seconds(self):
        self.assertEqual(self.poll(64)['quiet_floor'],47)
        self.hold(46,5)
        self.assertEqual(self.poll(46,.99)['quiet_floor'],47)
        self.assertEqual(self.poll(46,.01)['quiet_floor'],31)

    def test_hot_cooldown_resets_on_rebound_without_losing_normal_deadline(self):
        self.poll(58)
        for temp in ([46]*5+[47])*5:
            self.assertEqual(self.poll(temp)['quiet_floor'],47)
        self.assertEqual(self.poll(47)['quiet_floor'],31)

    def test_hot_reentry_resets_both_deadlines(self):
        self.poll(58)
        self.hold(48,24)
        self.hold(46,5)
        self.assertEqual(self.poll(58)['quiet_floor'],47)
        self.assertEqual(self.hold(46,5)['quiet_floor'],47)
        self.assertEqual(self.poll(46)['quiet_floor'],31)

    def test_hot_fallback_and_fast_deadline_can_coincide(self):
        self.poll(58)
        self.hold(52,25)
        self.assertEqual(self.hold(46,5)['quiet_floor'],47)
        self.assertEqual(self.poll(46)['quiet_floor'],31)

    def test_fast_hot_release_waits_for_confirmed_rotation(self):
        self.poll(58,rpm=0)
        for t in range(1,7):
            state = self.poll(39,rpm=0 if t < 4 else 2000)
            self.assertEqual(state['quiet_floor'],47)
        self.assertEqual(self.poll(39,rpm=2000)['quiet_floor'],31)

    def test_hot_rebound_during_save_keeps_remaining_normal_cooldown(self):
        from unittest.mock import patch
        self.poll(58)
        self.hold(48,20)
        self.hold(46,5)
        before = list(self.io.log)
        save = self.io.save
        def reheat(record):
            save(record)
            self.io.mem[0x68] = 48
        with patch.object(self.io,'save',reheat):
            self.assertEqual(self.poll(46)['quiet_floor'],47)
        self.assertEqual(before,self.io.log)
        self.assertIn('4 s left',self.poll(48)['quiet_reason'])
        self.assertEqual(self.hold(48,4)['quiet_floor'],31)

    def test_hot_release_preflight_fault_restores(self):
        from unittest.mock import patch
        self.poll(58)
        self.hold(46,5)
        save = self.io.save
        def fault(record):
            save(record)
            self.io.mem[0x68] = 255
        with patch.object(self.io,'save',fault):
            with self.assertRaisesRegex(ValueError,'telemetry changed'):
                self.poll(46)
        self.assertEqual(self.ctrl.tables(),(core.CPU,core.GPU))
        self.assertEqual(self.io.mem[core.MODE],core.AUTO)
        self.assertFalse(self.ctrl.active)

    def test_higher_temperatures_keep_full_hold(self):
        for temp,floor in ((65,54),(72,61),(79,68),(86,75)):
            with self.subTest(temp=temp):
                self.setUp()
                self.poll(58)
                self.hold(46,5)
                self.assertEqual(self.poll(temp)['quiet_floor'],floor)
                for _ in range(30):
                    self.assertEqual(self.poll(38)['quiet_floor'],floor)
                self.assertEqual(self.poll(38)['quiet_floor'],31)

    def test_hot_exit_forces_full_low_dwell_even_when_stop_eligible(self):
        self.assertEqual(self.hold(46,4)['quiet_start'],'early')
        self.hold(43,65)
        self.assertEqual(self.poll(65)['quiet_floor'],54)
        self.assertEqual(self.hold(38,30)['quiet_floor'],54)
        self.assertEqual(self.poll(38)['quiet_floor'],31)
        self.assertEqual(self.hold(38,9)['quiet_floor'],31)
        self.assertEqual(self.poll(38)['quiet_floor'],0)
        self.assertEqual([v for a,v in self.io.log if a==0x72],[31,54,31,0])

    def test_fast_hot_exit_does_not_skip_cooling_or_block_reheating(self):
        self.hold(46,65)
        self.poll(58)
        self.assertEqual(self.hold(38,6)['quiet_floor'],31)
        self.assertEqual(self.poll(65)['quiet_floor'],54)
        self.assertEqual(self.hold(38,31)['quiet_floor'],31)
        self.assertEqual(self.hold(38,10)['quiet_floor'],0)

    def test_hot_exit_to_moderate_and_never_delay_heat_during_dwell(self):
        self.hold(46,65)
        self.poll(58)
        self.hold(54,30)
        self.assertEqual(self.poll(54)['quiet_floor'],40)
        self.assertEqual(self.hold(41,11)['quiet_floor'],31)
        self.assertEqual(self.poll(65)['quiet_floor'],54)

    def test_higher_step_resets_mild_entry(self):
        self.hold(52,5)
        self.poll(60)
        self.hold(38,31)
        self.moderate()

    def test_zero_to_hot_start_and_stop_rearm(self):
        self.assertEqual(self.poll(58)['quiet_start'],'hot')
        self.assertEqual(self.hold(38,61)['quiet_floor'],0)
        self.assertNotIn('quiet_start',self.poll(43))
        self.assertEqual(self.hold(46,4)['quiet_start'],'early')

    def test_continuous_mode_uses_fast_release_and_never_stops(self):
        self.ctrl.restore()
        self.ctrl.request(dict(op='apply', policy='quiet',
                               cpu=core.QUIET_CPU, gpu=core.GPU), True)
        self.hold(39,7)
        self.moderate()
        self.assertEqual(self.hold(46,5)['quiet_floor'],40)
        self.assertEqual(self.poll(46)['quiet_floor'],31)
        self.assertEqual(self.hold(36,90)['quiet_floor'],31)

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
        self.assertEqual(self.hold(46,4)['quiet_floor'],31)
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
