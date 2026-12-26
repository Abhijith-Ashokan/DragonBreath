"""Desktop automation stays within an authorized run."""
import json
import unittest
from unittest.mock import patch, MagicMock

from tests import test_close, test_switching

if test_close.gi:
    from desktop.session_power import Rules, running_target, KEEP


@unittest.skipUnless(test_close.gi, 'Needs PyGObject')
class Options(unittest.TestCase):
    setUp = test_switching.SwitchTests.setUp
    commands = test_switching.SwitchTests.commands

    def test_explicit_opt_in_and_migration(self):
        old = vars(Rules(resume=True,desktop=True)).copy()
        for key in list(old):
            if key.startswith('app') or key in ('return_boost','prompt_login'):
                del old[key]
        path = self.a.events.path
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(old))
        self.assertEqual(Rules.load(path), Rules(resume=True,desktop=True))
        rules = Rules(app_quiet='firefox',applications=True,return_boost=True,prompt_login=True)
        self.a.events.save(rules)
        self.assertEqual(Rules.load(path), rules)
        for kw in [dict(app_quiet='../../bad'),dict(app_quiet='*'),
                   dict(app_steady='java',app_quiet='java'),dict(applications=1)]:
            with self.assertRaises(ValueError):
                Rules(**kw)

    def test_exact_executable_names_and_priority(self):
        rules = Rules(app_quiet='firefox',app_performance='java',applications=True)
        folder = self.base/'123'
        folder.mkdir()
        (folder/'exe').symlink_to('/opt/java-wrapper')
        self.assertEqual(running_target(rules,self.base),KEEP)
        (folder/'exe').unlink()
        (folder/'exe').symlink_to('/opt/java')
        self.assertEqual(running_target(rules,self.base),'Performance')
        (self.base/'456').mkdir()
        (self.base/'456'/'exe').symlink_to('/opt/firefox')
        self.assertEqual(running_target(rules,self.base),'Quiet')
        with patch('desktop.session_power.os.scandir') as scan:
            self.assertEqual(running_target(Rules(),self.base),KEEP)
            scan.assert_not_called()

    def start_boost(self):
        a=self.a
        a.events.rules=Rules(return_boost=True)
        a.tray_profile('Cooler Boost')
        a.confirm.call_args.args[3]()
        a.receive(a.proc,self.auto)
        a.receive(a.proc,dict(self.auto,active='boost',boost=True))
        self.assertEqual([x['op'] for x in self.commands()],['restore','boost'])
        self.assertIsNotNone(a.events.boost_return)

    def test_clean_expiry_returns_once(self):
        self.start_boost()
        a=self.a
        a.requests.append('read')
        a.receive(a.proc,dict(self.auto,end_reason='completed',cpu_periods=[0,0],gpu_periods=[0,0]))
        self.assertEqual(self.commands()[-1]['policy'],'quiet-stop')
        self.assertIsNone(a.events.boost_return)
        a.receive(a.proc,self.quiet)
        self.assertEqual(len(self.commands()),3)

    def test_stop_does_not_restart(self):
        self.start_boost()
        a=self.a
        a.command('restore')
        a.receive(a.proc,self.auto)
        self.assertEqual(self.commands()[-1],{'op':'restore'})
        self.assertIsNone(a.events.boost_return)

    def test_fault_hot_missing_guard_or_power_edge_discards_return(self):
        self.start_boost()
        a=self.a
        saved=a.events.boost_return
        for changes in (dict(gpu_periods=[0,170]),dict(end_reason='controller_fault'),dict(cpu=70),dict(pending=True),dict(original=False)):
            a.events.boost_return=saved
            a.sample=dict(self.auto,end_reason='completed',cpu_periods=[0,0],gpu_periods=[0,0])
            a.sample.update(changes)
            a.events.after_boost('read',None,None)
            self.assertIsNone(a.events.boost_return)
        a.sample=dict(self.auto,end_reason='completed',cpu_periods=[0,0],gpu_periods=[0,0])
        a.events.boost_return=saved
        a.events.after_boost('read','Battery',None)
        a.events.boost_return=saved
        a.guard.fd=None
        a.events.after_boost('read',None,None)
        self.assertEqual(len(self.commands()),2)

    def app_event(self):
        self.a.events.rules=Rules(applications=True,app_performance='java')
        proc=patch('desktop.session_power.running_target',return_value=KEEP)
        self.addCleanup(proc.stop)
        self.lookup=proc.start()
        self.a.receive(self.a.proc,self.quiet)
        self.lookup.return_value='Performance'
        self.approved=dict(self.quiet,validated=['Performance'])
        self.a.receive(self.a.proc,self.approved)
        self.assertFalse(self.commands())
        self.a.events.app_since-=3

    def test_app_change_and_exit_return_once(self):
        self.app_event()
        a=self.a
        a.receive(a.proc,self.approved)
        self.assertEqual(self.commands(),[dict(op='restore')])
        a.receive(a.proc,dict(self.auto,validated=['Performance']))
        self.assertEqual(self.commands()[-1]['preset'],'Performance')
        del self.approved['quiet_floor'],self.approved['quiet_reason']
        a.receive(a.proc,self.approved)
        self.lookup.return_value=KEEP
        a.receive(a.proc,self.approved)
        a.events.app_since-=3
        a.receive(a.proc,self.approved)
        self.assertEqual(self.commands()[-1],dict(op='restore'))
        a.receive(a.proc,self.auto)
        self.assertEqual(self.commands()[-1]['policy'],'quiet-stop')

    def test_unapproved_app_never_starts_a_trial(self):
        self.app_event()
        self.a.receive(self.a.proc,self.quiet)
        self.assertFalse(self.commands())

    def test_exit_during_handoff_cancels(self):
        self.app_event()
        a=self.a
        a.receive(a.proc,self.approved)
        self.lookup.return_value=KEEP
        a.receive(a.proc,dict(self.auto,validated=['Performance']))
        self.assertEqual(self.commands(),[dict(op='restore')])

    def test_pending_app_discarded_on_exit(self):
        self.app_event()
        a=self.a
        a.receive(a.proc,dict(self.approved,gpu=65))
        self.assertIsNotNone(a.events.deferred)
        self.lookup.return_value=KEEP
        a.receive(a.proc,self.approved)
        self.assertIsNone(a.events.deferred)
        self.assertFalse(self.commands())

    def test_login_offer_needs_confirmation_and_never_grants_control(self):
        a=self.a
        a.proc=a.sample=None
        a.control=False
        a.win.get_visible.return_value=False
        a.events.rules=Rules(prompt_login=True)
        a.offer_startup()
        a.confirm.assert_called_once()
        self.assertIsNone(a.proc)
        a.confirm.call_args.args[4]()
        self.assertIsNone(a.proc)

    def test_custom_hold_request_reset_by_builtin(self):
        a=self.a
        a.receive(a.proc,self.auto)
        a.custom_copy()
        a.holds=(0,30)
        a.command('test')
        self.assertEqual(self.commands()[-1]['holds'],[0,30])
        a.receive(a.proc,self.auto)
        a.select_target('Quiet')
        a.command('apply')
        self.assertNotIn('holds',self.commands()[-1])

    def test_gpu_prompt_requires_explicit_confirmation(self):
        a=self.a
        a.receive(a.proc,self.auto)
        a.ask_gpu_calibration()
        self.assertFalse(self.commands())
        a.confirm.call_args.args[3]()
        self.assertEqual(self.commands(),[dict(op='calibrate',fan='gpu')])

    def running_performance(self, **rules):
        self.app_event()
        a = self.a
        a.events.rules = Rules(applications=True, app_performance='java', **rules)
        a.receive(a.proc, self.approved)
        self.valid_auto = dict(self.auto, validated=['Performance'])
        a.receive(a.proc, self.valid_auto)
        self.assertEqual(self.commands()[-1]['preset'], 'Performance')
        del self.approved['quiet_floor'], self.approved['quiet_reason']
        a.receive(a.proc, self.approved)
        self.assertEqual(a.active_profile(), 'Performance')
        self.assertEqual(a.events.app_previous, 'Quiet')

    def settle_app(self, target, **readings):
        a = self.a
        self.lookup.return_value = target
        sample = dict(self.approved, **readings)
        a.receive(a.proc, sample)
        a.events.app_since -= 3
        a.receive(a.proc, sample)

    def verify_return(self):
        a = self.a
        self.assertEqual(self.commands()[-1], dict(op='restore'))
        a.receive(a.proc, self.valid_auto)
        self.assertEqual(self.commands()[-1]['policy'], 'quiet-stop')
        a.receive(a.proc, self.quiet)
        self.assertIsNone(a.events.app_previous)
        self.assertEqual(a.active_profile(), 'Quiet')

    def test_reopened_app_preserves_return_until_cool(self):
        self.running_performance()
        a = self.a
        self.settle_app(KEEP, cpu=70)
        self.assertIsNotNone(a.events.deferred)
        self.settle_app('Performance', cpu=70)
        self.assertIsNone(a.events.deferred)
        self.settle_app(KEEP, gpu=65)
        a.receive(a.proc, self.approved)
        self.assertEqual(len(self.commands()), 2)
        self.assertIsNotNone(a.events.deferred)
        a.events.deferred.cool_since -= 3
        a.receive(a.proc, self.approved)
        self.verify_return()

    def resume_performance(self, app_after='Performance', unplug=False):
        a = self.a
        a.power = MagicMock()
        a.power.snapshot.return_value = dict(power_source='AC')
        self.running_performance(resume=True, switch=True, battery='Performance')
        a.command('read')
        a.prepare_sleep()
        a.receive(a.proc, self.approved)
        a.receive(a.proc, dict(self.valid_auto, parked=True))
        self.lookup.return_value = app_after
        if unplug:
            a.power.snapshot.return_value = dict(power_source='Battery')
        with patch('desktop.session_power.GLib.timeout_add') as later:
            a.events.resume()
            _, callback, plan = later.call_args.args
            self.assertFalse(callback(plan))
        a.receive(a.proc, dict(self.valid_auto, awake=True))
        self.assertEqual(self.commands()[-1]['preset'], 'Performance')
        a.receive(a.proc, self.approved)

    def test_app_exit_after_verified_resume_returns_to_original(self):
        self.resume_performance()
        self.settle_app(KEEP)
        self.verify_return()

    def test_exit_during_sleep_needs_fresh_debounce(self):
        self.resume_performance(app_after=KEEP)
        a = self.a
        self.assertFalse(a.handoff)
        a.events.app_since -= 3
        a.receive(a.proc, self.approved)
        self.verify_return()

    def test_mapped_power_change_on_wake_supersedes_app_return(self):
        self.resume_performance(unplug=True)
        self.assertIsNone(self.a.events.app_previous)
        self.settle_app(KEEP)
        self.assertFalse(self.a.handoff)

    def test_custom_hold_explains_blocked_power_switch(self):
        a = self.a
        a.events.rules = Rules(switch=True)
        a.power = MagicMock()
        a.message = MagicMock()
        a.holds = (15, 0)
        sample = dict(self.auto, active='apply', original=False, mode=self.quiet['mode'],
                      held_minimum=[0, 0])
        for source in ('AC', 'Battery'):
            a.power.snapshot.return_value = dict(power_source=source)
            a.receive(a.proc, sample)
        a.events.edge.since -= 3
        a.receive(a.proc, sample)
        self.assertFalse(self.commands())
        self.assertIsNone(a.events.deferred)
        self.assertIn('Automatic switching paused', a.message.set_text.call_args.args[0])
        a.receive(a.proc, dict(sample, warning='Check fan'))
        self.assertEqual(a.message.set_text.call_args.args[0], 'Check fan')

    def test_brief_restart_rechecks_exit_before_return(self):
        self.running_performance()
        a = self.a
        self.settle_app(KEEP, cpu=70)
        self.lookup.return_value = 'Performance'
        a.receive(a.proc, self.approved)
        self.assertIsNone(a.events.deferred)
        self.lookup.return_value = KEEP
        a.receive(a.proc, self.approved)
        self.assertFalse(a.handoff)
        a.events.app_since -= 3
        a.receive(a.proc, self.approved)
        self.verify_return()

    def test_unknown_app_reading_after_wake_is_not_an_exit(self):
        self.resume_performance(app_after=None)
        a = self.a
        a.receive(a.proc, self.approved)
        self.assertFalse(a.handoff)
        self.settle_app(KEEP)
        self.verify_return()

    def test_manual_profile_resets_return(self):
        self.running_performance()
        a = self.a
        a.requests.append('apply')
        a.receive(a.proc, self.approved)
        self.assertIsNone(a.events.app_previous)
        self.settle_app(KEEP)
        self.assertFalse(a.handoff)

    def test_return_after_boost_and_app_exit(self):
        self.running_performance(return_boost=True)
        a = self.a
        a.tray_profile('Cooler Boost')
        a.confirm.call_args.args[3]()
        a.receive(a.proc, self.valid_auto)
        a.receive(a.proc, dict(self.valid_auto, active='boost', boost=True))
        self.assertEqual(self.commands()[-1]['op'], 'boost')
        a.requests.append('read')
        a.receive(a.proc, dict(self.valid_auto, end_reason='completed',
                               cpu_periods=[0, 0], gpu_periods=[0, 0]))
        self.assertEqual(self.commands()[-1]['preset'], 'Performance')
        a.receive(a.proc, self.approved)
        self.settle_app(KEEP)
        self.verify_return()

    def exit_while_unplugging(self, offset, battery=KEEP):
        a = self.a
        a.power = MagicMock()
        a.power.snapshot.return_value = dict(power_source='AC')
        self.running_performance(switch=True, battery=battery)
        self.lookup.return_value = KEEP
        clock = patch('desktop.session_power.time')
        self.addCleanup(clock.stop)
        self.clock = clock.start()

        def poll(second):
            self.clock.monotonic.return_value = second
            if second == offset:
                a.power.snapshot.return_value = dict(power_source='Battery')
            a.receive(a.proc, self.approved)

        for second in range(4):
            poll(second)
        self.assertIsNone(a.handoff)
        return poll

    def test_exit_one_second_before_unmapped_power_change(self):
        poll = self.exit_while_unplugging(1)
        poll(4)
        self.verify_return()

    def test_exit_while_charger_settles_waits_for_stable_power(self):
        poll = self.exit_while_unplugging(3)
        poll(4)
        poll(5)
        self.assertIsNone(self.a.handoff)
        poll(6)
        self.verify_return()

    def test_mapped_charger_change_supersedes_pending_exit(self):
        poll = self.exit_while_unplugging(1, 'Performance')
        poll(4)
        self.assertIsNone(self.a.events.app_previous)
        self.assertIsNone(self.a.handoff)

    def test_restart_cancels_exit_during_power_change(self):
        poll = self.exit_while_unplugging(2)
        self.lookup.return_value = 'Performance'
        for second in range(4, 8):
            poll(second)
        self.assertIsNone(self.a.handoff)
        self.settle_app(KEEP)
        self.verify_return()

    def test_manual_preview_discards_exit_waiting_for_charger(self):
        poll = self.exit_while_unplugging(1)
        self.a.preview_preset('Steady')
        self.a.preview_preset('Performance')
        poll(4)
        self.assertIsNone(self.a.handoff)

    def test_modified_saved_profile_resume_banner(self):
        a = self.a
        a.receive(a.proc, self.auto)
        pair = [list(row) for row in self.gui.core.FIXED_PRESETS['Steady']]
        a.prefs.save('CAD', pair, False)
        a.select_target(('CAD', pair, False))
        a.events.rules = Rules(resume=True)
        a.message = MagicMock()
        state = dict(self.auto, mode=self.quiet['mode'], original=False, active='apply')

        def banner():
            state['custom_trials'] = [self.gui.core.profiles.custom_key(a.values, a.policy())]
            a.receive(a.proc, state)
            return a.message.set_text.call_args.args[0]

        self.assertIn('Resume checks enabled', banner())
        a.receive(a.proc, self.auto)
        a.custom_limit = True
        self.assertNotIn('Resume checks enabled', banner())
        a.receive(a.proc, self.auto)
        a.custom_limit = False
        a.values[0][0] = 0
        a.sync()
        self.assertNotIn('Resume checks enabled', banner())
        a.prepare_sleep()
        self.assertEqual(self.commands()[-1]['op'], 'monitor')

    def test_brief_restart_while_charger_settles_requires_fresh_exit(self):
        poll = self.exit_while_unplugging(2)
        self.lookup.return_value = 'Performance'
        poll(4)
        self.lookup.return_value = KEEP
        for second in range(5, 8):
            poll(second)
            self.assertIsNone(self.a.handoff)
        poll(8)
        self.verify_return()
