"""Power changes during a hot Performance run, with simulated controller replies."""
import unittest
from unittest.mock import MagicMock, patch

import controller as core
from tests import test_close
from tests import test_switching

if test_close.gi:
    from desktop.session_power import Rules, CUSTOM, KEEP


@unittest.skipUnless(test_close.gi, 'Needs PyGObject')
class DeferredTests(unittest.TestCase):
    commands = test_switching.SwitchTests.commands

    def setUp(self):
        test_switching.SwitchTests.setUp(self)
        a = self.a
        a.receive(a.proc, self.auto)
        a.select_target('Performance')
        a.events.rules = Rules(switch=True, ac=KEEP)
        a.power = MagicMock()
        a.message = MagicMock()  # Separate the banner from other mocked GTK labels.
        self.run = dict(self.quiet, validated=['Performance'], gr=3100, cr=3300)
        del self.run['quiet_floor'], self.run['quiet_reason']
        self.now = 0
        clock = patch('desktop.session_power.time')
        clock.start().monotonic.side_effect = lambda: self.now
        self.addCleanup(clock.stop)
        self.tick(source='AC')

    def tick(self, source='Battery', cpu=69, gpu=64, mode='balanced', **extra):
        self.now += 1
        self.a.power.snapshot.return_value = dict(power_source=source, power_profile=mode)
        s = dict(self.run, cpu=cpu, gpu=gpu)
        s['warning'] = core.heat_warning(s)
        s.update(extra)
        self.a.receive(self.a.proc, s)

    def settle(self, **kw):
        for _ in range(4):
            self.tick(**kw)

    def defer(self, **kw):
        self.settle(**(kw or dict(cpu=70)))
        self.assertIsNotNone(self.a.events.deferred)
        self.assertEqual(self.commands(), [])

    def test_hot_unplug_then_cool_restores_once_and_applies_quiet(self):
        self.defer()
        self.tick(cpu=70)
        self.assertIn('Quiet pending', self.a.message.set_text.call_args.args[0])
        for _ in range(3):
            self.tick()
        self.assertFalse(self.commands())
        self.tick()
        self.assertEqual(self.commands(), [{'op': 'restore'}])
        self.assertIsNone(self.a.events.deferred)
        self.a.receive(self.a.proc, self.auto)
        self.assertEqual([cmd['op'] for cmd in self.commands()], ['restore', 'apply'])
        self.assertEqual(self.commands()[-1]['policy'], 'quiet-stop')
        for _ in range(6):
            self.a.receive(self.a.proc, self.quiet)
        self.assertEqual(len(self.commands()), 2)

    def test_gpu_limit_and_reheat_restart_cool_time(self):
        self.defer(gpu=65)
        for hot in (dict(cpu=70), dict(gpu=65), dict(cpu=81, gpu=78)):
            for _ in range(3):
                self.tick()
            self.tick(**hot)
            self.assertFalse(self.commands())
        self.assertIn('High temperature', self.a.message.set_text.call_args.args[0])
        self.settle()
        self.assertEqual(self.commands(), [{'op': 'restore'}])

    def test_already_cool_needs_only_source_debounce(self):
        self.settle()
        self.assertEqual(self.commands(), [{'op': 'restore'}])

    def test_one_replug_reading_cancels_even_if_immediately_unplugged(self):
        self.defer()
        self.tick(source='AC')
        self.settle()
        self.assertFalse(self.commands())

    def test_missing_source_then_recovery_is_a_new_baseline(self):
        self.defer()
        self.tick(source=None)
        self.settle()
        self.assertFalse(self.commands())

    def test_replug_during_restore_prevents_application(self):
        self.defer()
        self.settle()
        self.a.power.snapshot.return_value['power_source'] = 'AC'
        self.a.receive(self.a.proc, self.auto)
        self.assertEqual(self.commands(), [{'op': 'restore'}])
        self.assertIsNone(self.a.events.switch_source)

    def test_manual_preview_even_if_closed_between_samples(self):
        self.defer()
        self.tick()
        self.a.preview_preset('Steady')
        self.a.preview_preset('Performance')
        self.assertIsNone(self.a.preview)
        self.settle()
        self.assertFalse(self.commands())

    def test_cancelled_manual_switch_still_overrides_retry(self):
        self.defer()
        self.tick()
        self.a.request_switch('Steady')
        self.a.confirm.call_args.args[4]()
        self.settle()
        self.assertFalse(self.commands())

    def test_fault_ends_run_without_retry_in_next_session(self):
        self.defer()
        self.a.receive(self.a.proc, dict(self.auto, end_reason='controller_fault'))
        self.assertIsNone(self.a.events.deferred)
        self.settle()
        self.assertFalse(self.commands())

    def test_sleep_discards_hot_switch(self):
        self.a.events.rules = Rules(switch=True, resume=True)
        self.defer()
        self.a.prepare_sleep()
        self.assertIsNone(self.a.events.deferred)
        self.assertIsNone(self.a.events.plan)
        self.assertEqual(self.commands(), [{'op': 'monitor'}])

    def test_park_during_cooldown_remembers_only_the_running_profile(self):
        self.a.events.rules = Rules(switch=True, resume=True)
        self.defer()
        self.tick()
        self.a.prepare_sleep()
        self.assertIsNone(self.a.events.deferred)
        self.assertEqual(self.a.events.plan.profile, 'Performance')
        self.assertEqual(self.commands(), [{'op': 'park'}])

    def test_loss_of_sleep_guard_cancels(self):
        self.defer()
        self.a.guard.fd = None
        self.tick()
        self.a.guard.fd = 3
        self.settle()
        self.assertFalse(self.commands())

    def test_nonthermal_warning_cancels(self):
        self.defer()
        self.tick(cpu=80, warning='Check the fan.')
        self.settle()
        self.assertFalse(self.commands())

    def test_invalid_sensor_does_not_queue(self):
        self.settle(cpu=111)
        self.assertIsNone(self.a.events.deferred)
        self.settle()
        self.assertFalse(self.commands())

    def test_lost_validation_cancels(self):
        self.defer()
        self.tick(validated=[])
        self.settle()
        self.assertFalse(self.commands())

    def test_saved_target_changed_while_hot(self):
        pair = core.FIXED_PRESETS['Steady']
        self.a.prefs.save('CAD', pair, True)
        self.a.events.rules = Rules(switch=True, battery=CUSTOM+'CAD')
        self.run['custom_trials'] = [core.profiles.custom_key(pair, 'custom-no-turbo')]
        self.defer()
        self.a.prefs.remove('CAD')
        self.a.prefs.save('CAD', pair, False)
        self.settle()
        self.assertFalse(self.commands())

    def test_simultaneous_desktop_mapping_keeps_priority(self):
        self.a.events.rules = Rules(switch=True, desktop=True, saver='Steady')
        self.run['validated'].append('Steady')
        self.tick(source='AC')
        self.defer(mode='power-saver', cpu=70)
        self.settle(mode='power-saver')
        self.assertEqual(self.a.handoff, ('Steady', 'apply'))
        self.assertEqual(self.commands(), [{'op': 'restore'}])
