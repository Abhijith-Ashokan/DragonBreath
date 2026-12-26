"""Simulate sleep, charger changes and loss of authorization without hardware."""
import json
import unittest
from unittest.mock import patch, MagicMock

import controller as core
from demo import Dummy, SimTurbo
from tests import test_close
from tests import test_switching

if test_close.gi:
    from desktop.session_power import Rules, SourceChange


class HelperPowerTests(unittest.TestCase):
    def setUp(self):
        self.ec = Dummy()
        self.turbo = SimTurbo()
        self.c = core.Controller(self.ec, turbo=self.turbo)
        self.quiet = dict(op='apply', policy='quiet-stop', cpu=core.QUIET_CPU,
                          gpu=core.GPU, disable_turbo=True)
        self.c.request(self.quiet, True)

    def test_park_restores_turbo_then_wake_is_read_only(self):
        self.assertFalse(self.turbo.enabled())
        result = core.park(self.c, True)
        self.assertTrue(result['parked'] and result['original'])
        self.assertEqual(self.ec.mem[core.MODE], core.AUTO)
        self.assertTrue(self.turbo.enabled())
        self.assertIsNone(self.ec.saved())
        writes = self.ec.log[:]
        self.assertTrue(core.wake(self.c)['awake'])
        self.assertEqual(self.ec.log, writes)
        self.assertFalse(self.c.changed)

    def test_no_trial_monitor_or_unapproved_resume(self):
        with self.assertRaises(ValueError):
            core.park(self.c, False)
        self.c.active = 'test'
        with self.assertRaises(ValueError):
            core.park(self.c, True)
        self.c.active = 'apply'
        for profile in (core.profiles.CUSTOM, core.profiles.BALANCED):
            self.c.profile = profile
            with self.assertRaises(ValueError):
                core.park(self.c, True)

    def test_bad_wake_state_never_writes(self):
        core.park(self.c, True)
        writes = self.ec.log[:]
        for addr, value in ((0xa0, 0), (core.MODE, core.ADV), (core.BOOST, 128),
                            (0x68, 70), (0x80, 65), (0x72, 40), (0xcd, 1)):
            with self.subTest(addr=addr):
                old = self.ec.mem[addr]
                self.ec.mem[addr] = value
                with self.assertRaises(ValueError):
                    core.wake(self.c)
                self.ec.mem[addr] = old
        self.assertEqual(writes, self.ec.log)

    def serve(self, second, gap=3600, awake=4):
        times = [1., 1.]
        replies = []

        def send(_, data):
            replies.append(json.loads(data))
            if len(replies) == 1:
                times[0] += gap + awake
                times[1] += awake
            return len(data)

        with patch.object(core.os, 'set_blocking'), patch.object(core.select, 'select', return_value=([0],[],[])), \
             patch.object(core.os, 'write', side_effect=send), patch.object(core, 'clock', side_effect=lambda:times[0]), \
             patch.object(core.time, 'monotonic', side_effect=lambda:times[1]), \
             patch.object(core.os, 'read', side_effect=[b'{"op":"park"}\n', second, b'']):
            core.serve(self.c, True)
        return replies

    def test_paired_wake_survives_suspend_gap(self):
        park, wake = self.serve(b'{"op":"wake"}\n')
        self.assertTrue(park['parked'] and wake['awake'])
        self.assertFalse(self.c.changed)

    def test_expired_session(self):
        self.assertEqual(len(self.serve(b'{"op":"wake"}\n', awake=31)), 1)
        self.assertFalse(self.c.changed)

    def test_aborted_sleep(self):
        with self.assertRaisesRegex(ValueError, 'matching suspend'):
            self.serve(b'{"op":"wake"}\n', gap=0)
        self.assertFalse(self.c.changed)

    def test_no_queued_actions(self):
        with self.assertRaisesRegex(ValueError, 'matching suspend'):
            self.serve(b'{"op":"wake"}\n{"op":"boost"}\n')
        self.assertFalse(self.c.changed)


@unittest.skipUnless(test_close.gi, 'Needs PyGObject')
class PowerEventsTests(unittest.TestCase):
    setUp = test_switching.SwitchTests.setUp
    commands = test_switching.SwitchTests.commands

    def test_choices_default_off_and_corruption(self):
        events = self.a.events
        self.assertFalse(events.rules.switch or events.rules.resume)
        options = Rules(True, True, 'Steady', 'Keep current')
        events.save(options)
        self.assertEqual(Rules.load(events.path), options)
        for obj in (dict(resume=1), dict(switch='yes'), dict(ac='Custom'),
                    dict(battery='Cooler Boost'), dict(extra=0)):
            events.path.write_text(json.dumps({**vars(options), **obj}))
            self.assertEqual(Rules.load(events.path), Rules())

    def test_unstable_and_unknown_power(self):
        edge = SourceChange()
        values = ['AC', 'Battery', 'AC', 'Battery', None, 'Battery',
                  'AC', 'AC', 'AC', 'AC', 'AC']
        self.assertEqual([i for i, v in enumerate(values) if edge.observe(v, i)], [9])

    def source(self, name):
        self.a.power = MagicMock()
        self.a.power.snapshot.return_value = dict(power_source=name)

    def to_ac(self, validated=True):
        a = self.a
        a.events.rules = Rules(switch=True)
        self.source('Battery')
        a.receive(a.proc, self.quiet)
        self.source('AC')
        sample = dict(self.quiet, validated=['Balanced'] if validated else [])
        a.receive(a.proc, sample)
        self.assertEqual(self.commands(), [])
        a.events.edge.since -= 3
        a.receive(a.proc, sample)

    def test_manual_tray_selection_resets_previous_source_event(self):
        a = self.a
        a.events.rules = Rules(switch=True)
        a.events.edge.observe('Battery', 0)
        a.events.edge.observe('AC', 1)
        self.source('AC')
        a.return_to_tray = True
        a.requests.append('apply')
        a.receive(a.proc, self.quiet)
        a.receive(a.proc, dict(self.quiet, validated=['Balanced']))
        self.assertEqual(self.commands(), [])
        self.assertEqual(a.events.edge.stable, 'AC')

    def test_source_change_verifies_restoration_first(self):
        self.to_ac()
        a = self.a
        self.assertEqual(self.commands(), [dict(op='restore')])
        a.receive(a.proc, dict(self.auto, validated=['Balanced']))
        self.assertEqual(self.commands()[-1]['preset'], 'Balanced')
        self.assertEqual(self.commands()[-1]['op'], 'apply')

    def test_no_automatic_trials(self):
        self.to_ac(False)
        self.assertEqual(self.commands(), [])
        self.assertIn('skipped', self.a.events.note)

    def test_source_changed_during_restore(self):
        self.to_ac()
        self.source('Battery')
        self.a.receive(self.a.proc, dict(self.auto, validated=['Balanced']))
        self.assertEqual(self.commands(), [dict(op='restore')])

    def test_never_take_over_user_preview(self):
        self.a.preview = 'Performance'
        self.to_ac()
        self.assertEqual(self.commands(), [])

    def park(self):
        a = self.a
        a.events.rules = Rules(resume=True)
        a.command('read')
        a.prepare_sleep()
        self.assertEqual(self.commands()[-1]['op'], 'park')
        a.receive(a.proc, self.quiet)
        a.guard.drop_delay.assert_not_called()
        a.receive(a.proc, dict(self.auto, parked=True))
        a.guard.drop_delay.assert_called_once()
        self.assertFalse(a.tray_choices())
        self.assertEqual(a.runs.completed[0].end_reason, 'sleep')
        a.poll()
        self.assertEqual(len(self.commands()), 2)

    def settle(self):
        with patch('desktop.session_power.GLib.timeout_add') as later:
            self.a.events.resume()
            _, callback, plan = later.call_args.args
            return lambda: callback(plan)

    def hidden(self):
        self.a.win.get_visible.return_value = False
        self.a.win.present.reset_mock()

    def end_monitor(self, gap, status=0, **extra):
        a = self.a
        self.hidden()
        a.message = MagicMock()
        # A standalone monitoring session never receives a sleep signal.
        a.receive(a.proc, self.auto)
        a.control = False
        a.receive(a.proc, dict(self.auto, **extra))
        self.hidden()
        a.monitor_time -= gap
        a.proc.returncode = status
        a.ended(a.proc, '')
        self.assertIsNone(a.proc)

    def test_normal_monitor_exit_after_sleep_stays_hidden(self):
        self.end_monitor(3600)
        self.a.win.present.assert_not_called()
        self.assertIn('Monitoring ended during sleep', self.a.message.set_text.call_args.args[0])

    def test_ordinary_monitor_exit_still_shows_window(self):
        self.end_monitor(0)
        self.a.win.present.assert_called_once()

    def test_monitor_error_after_sleep_still_shows_window(self):
        self.end_monitor(3600, status=1)
        self.a.win.present.assert_called_once()

    def stop_for_sleep(self):
        a = self.a
        self.hidden()
        a.message = MagicMock()
        a.prepare_sleep()
        self.assertEqual(self.commands(), [{'op': 'monitor'}])
        a.receive(a.proc, dict(self.auto, monitor_ready=True))
        a.proc.stdin.close.assert_called_once()
        return a.proc

    def test_verified_sleep_exit_needs_no_timing_guess(self):
        a = self.a
        helper = self.stop_for_sleep()
        a.poll()
        self.assertEqual(self.commands(), [{'op': 'monitor'}])
        self.assertFalse(a.tray_choices())
        helper.returncode = 0
        a.ended(helper, '')
        self.assertIsNone(a.proc)
        self.assertEqual(a.runs.completed[0].end_reason, 'sleep')
        a.win.present.assert_not_called()
        self.assertIn('Automatic verified', a.message.set_text.call_args.args[0])

    def test_queued_read_cannot_reopen_after_verified_sleep(self):
        a = self.a
        helper = self.stop_for_sleep()
        a.receive(helper, self.auto)
        helper.returncode = 0
        a.ended(helper, '')
        a.receive(helper, self.quiet)
        self.assertIsNone(a.proc)
        self.assertIsNone(a.sample)
        a.win.present.assert_not_called()

    def test_unverified_sleep_exit_remains_visible(self):
        a = self.a
        self.hidden()
        a.prepare_sleep()
        a.proc.returncode = 0
        a.ended(a.proc, '')
        a.win.present.assert_called_once()
        self.assertIsNone(a.proc)

    def test_recovery_pending_cannot_be_a_clean_sleep(self):
        a = self.a
        self.hidden()
        a.prepare_sleep()
        a.receive(a.proc, dict(self.auto, monitor_ready=True, pending=True))
        self.assertIsNone(a.proc)
        a.win.present.assert_called_once()

    def test_nonzero_exit_after_verified_sleep_stays_visible(self):
        helper = self.stop_for_sleep()
        helper.returncode = 1
        self.a.ended(helper, '')
        self.a.win.present.assert_called_once()

    def test_helper_message_after_verified_sleep_stays_visible(self):
        helper = self.stop_for_sleep()
        helper.returncode = 0
        self.a.ended(helper, 'Unexpected error')
        self.a.win.present.assert_called_once()
        self.assertIn('Unexpected error', self.a.message.set_text.call_args.args[0])

    def test_parked_helper_exit_is_a_resume_failure(self):
        a = self.a
        self.hidden()
        a.message = MagicMock()
        self.park()
        a.proc.returncode = 0
        a.ended(a.proc, '')
        a.win.present.assert_called_once()
        self.assertIn('Resume interrupted', a.message.set_text.call_args.args[0])

    def test_hidden_resume_survives_temporary_tray_loss(self):
        a = self.a
        self.hidden()
        self.park()
        with patch('desktop.session_power.GLib.timeout_add'):
            a.tray_status(False)
            token = a.tray_loss
        self.settle()()
        a.receive(a.proc, dict(self.auto, awake=True))
        a.receive(a.proc, self.quiet)
        a.tray_status(True)
        a.check_tray_loss(token)
        a.tray.check_screen_lock.assert_not_called()
        a.win.present.assert_not_called()
        self.assertEqual(a.active_profile(), 'Quiet')

    def test_locked_desktop_and_late_registration(self):
        a = self.a
        self.hidden()
        with patch('desktop.session_power.GLib.timeout_add') as later:
            a.tray_status(False)
            old = a.tray_loss
            a.check_tray_loss(old)
            a.tray.check_screen_lock.call_args.args[0](True)
            self.assertEqual(later.call_count, 2)
            a.check_tray_loss(old)
            late = a.tray.check_screen_lock.call_args.args[0]
            a.tray_status(True)
            a.tray_status(False)
            late(False)
            self.assertIsNot(old, a.tray_loss)
            a.win.present.assert_not_called()
            a.check_tray_loss(a.tray_loss)
            a.tray.check_screen_lock.call_args.args[0](False)
            a.win.present.assert_called_once()

    def test_warning_during_tray_loss_is_immediate(self):
        a = self.a
        self.hidden()
        with patch('desktop.session_power.GLib.timeout_add'):
            a.tray_status(False)
        a.receive(a.proc, dict(self.quiet, cpu=81, warning='High temperature'))
        a.win.present.assert_called_once()

    def test_manual_show_cancels_tray_fallback(self):
        a = self.a
        self.hidden()
        with patch('desktop.session_power.GLib.timeout_add'):
            a.tray_status(False)
        token = a.tray_loss
        a.present_window()
        a.check_tray_loss(token)
        a.win.present.assert_called_once()
        a.tray.check_screen_lock.assert_not_called()

    def test_successful_power_change_stays_in_tray(self):
        a = self.a
        self.hidden()
        self.to_ac()
        a.receive(a.proc, dict(self.auto, validated=['Balanced']))
        a.receive(a.proc, dict(self.quiet, validated=['Balanced']))
        self.assertEqual(a.active_profile(), 'Balanced')
        a.win.present.assert_not_called()

    def test_hidden_power_switch_failure_shows_window(self):
        a = self.a
        self.hidden()
        self.to_ac()
        a.receive(a.proc, dict(self.auto, restored_application=False, validated=['Balanced']))
        a.win.present.assert_called_once()
        self.assertEqual(self.commands(), [{'op': 'restore'}])

    def test_resume_and_new_run(self):
        self.park()
        a = self.a
        self.settle()()
        self.assertEqual(self.commands()[-1]['op'], 'wake')
        a.receive(a.proc, dict(self.auto, awake=True))
        self.assertEqual(self.commands()[-1]['policy'], 'quiet-stop')
        self.assertTrue(self.commands()[-1]['disable_turbo'])
        self.assertEqual(len(a.stamps), 1)
        a.receive(a.proc, self.quiet)
        self.assertIsNotNone(a.runs.current)

    def test_power_change_during_sleep(self):
        self.source('Battery')
        self.park()
        a = self.a
        a.events.rules = Rules(True, True)
        self.source('AC')
        self.settle()()
        a.receive(a.proc, dict(self.auto, awake=True, validated=['Balanced']))
        self.assertEqual(self.commands()[-1]['preset'], 'Balanced')

    def test_late_upower_update_waits_for_stable_reading(self):
        self.source('AC')
        self.park()
        a = self.a
        a.events.rules = Rules(True, True)
        callback = self.settle()
        self.source('Battery')
        self.assertTrue(callback())
        self.assertEqual(self.commands()[-1]['op'], 'park')
        self.assertFalse(callback())
        self.assertEqual(self.commands()[-1]['op'], 'wake')

    def test_reject_unvalidated_target_on_wake(self):
        self.source('Battery')
        self.park()
        a = self.a
        a.events.rules = Rules(True, True)
        self.source('AC')
        self.settle()()
        a.receive(a.proc, dict(self.auto, awake=True))
        self.assertEqual(self.commands()[-1]['op'], 'monitor')
        self.assertIsNone(a.events.plan)

    def test_never_resume_boost_or_trial(self):
        a = self.a
        a.events.rules = Rules(True, True)
        for action in ('test', 'boost', 'calibrate'):
            a.sample = dict(self.quiet, active=action)
            self.assertFalse(a.events.prepare())
        self.assertEqual(self.commands(), [])

    def test_guard_drops_delay_but_keeps_wake_subscription(self):
        from desktop.sleep_guard import SleepGuard, Gio, GLib
        guard = SleepGuard(MagicMock(), MagicMock())
        with patch.object(Gio, 'bus_get_sync') as connect:
            bus = connect.return_value
            fds = Gio.UnixFDList.new()
            fds.append(0)
            bus.call_with_unix_fd_list_sync.return_value = (GLib.Variant('(h)', (0,)), fds)
            self.assertTrue(guard.acquire())
            guard.drop_delay()
            bus.signal_unsubscribe.assert_not_called()
            for signal in ('PrepareForShutdown', 'PrepareForSleep'):
                guard.signal(bus, None, None, None, signal, GLib.Variant('(b)', (False,)))
            guard.wake.assert_called_once()
            guard.release()
            self.assertEqual(bus.signal_unsubscribe.call_count, 2)

    def test_quit_cancels_pending_wake(self):
        self.park()
        late = self.settle()
        self.a.close_window()
        late()
        self.assertEqual(len(self.commands()), 2)

    def test_shutdown_only_restores(self):
        a = self.a
        a.events.rules = Rules(True, True)
        a.prepare_sleep(shutdown=True)
        self.assertEqual(self.commands(), [dict(op='monitor')])

    def test_failed_inhibitor(self):
        self.park()
        self.a.guard.acquire.return_value = False
        self.a.events.resume()
        self.assertFalse(self.a.control)
        self.assertIsNone(self.a.events.plan)
