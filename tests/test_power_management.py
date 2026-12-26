"""Power management tests use simulated fans, Turbo and desktop events."""
from dataclasses import replace
import json
import unittest
from unittest.mock import patch, MagicMock

import controller as core
from tests import test_close
from tests import test_profiles_050
from tests import test_session_power
from tests import test_switching

if test_close.gi:
    from desktop.session_power import Rules, CUSTOM, KEEP, LAST, eligible


class TrialPowerTests(unittest.TestCase):
    setUp = test_profiles_050.Profiles.setUp
    session = test_profiles_050.Profiles.session
    advance = test_profiles_050.Profiles.advance

    def trial_limit(self, name):
        cmd = self.balanced if name == 'Balanced' else test_switching.named(name, 'test')
        self.io.rpm(0xca, 3200)
        cmd = dict(cmd, disable_turbo=True)
        s = self.c.request(cmd, True)
        self.assertFalse(self.turbo.enabled())
        self.assertIn('restore_turbo_boot', self.io.saved())
        self.assertFalse(self.advance(4, 2400)['turbo_enabled'])
        s = self.advance(s['remaining']-4)
        self.assertTrue(self.turbo.enabled())
        self.assertIn(name, s['limited_presets'])
        self.assertTrue(s['original'])
        return dict(cmd, op='apply')

    def test_turbo_interference_blocks_trial_approval(self):
        for second in (5, 90):
            self.c.request(dict(self.balanced, disable_turbo=True), True)
            self.advance(second-1, 2400)
            self.turbo.allowed = True
            result = self.advance(1)
            if second < 90:
                self.assertIn('Turbo Boost', result['warning'])
                self.turbo.allowed = False
                result = self.advance(90-second)
                self.assertFalse(self.turbo.allowed)
                self.turbo.allowed = True
            self.assertTrue(result['original'])
            self.assertNotIn('Balanced', result['validated'])
            self.assertIsNone(result['approved'])
            self.assertEqual(result['end_reason'], 'controller_fault')

    def test_limit_receipts_independent_across_restart(self):
        for name in ('Balanced', 'Performance', 'Steady'):
            with self.subTest(name=name):
                cmd = self.trial_limit(name)
                self.c = self.session()
                with self.assertRaisesRegex(ValueError, 'exact'):
                    self.c.request(dict(cmd, disable_turbo=False), True)
                self.c.request(cmd, True)
                self.assertFalse(self.turbo.enabled())
                self.assertTrue(core.park(self.c, True)['parked'])
                self.assertTrue(self.turbo.enabled())
                self.assertTrue(core.wake(self.c)['awake'])
                self.c.request(cmd, True)
                self.c.restore()
                self.assertTrue(self.turbo.enabled())

    def test_old_approval_cannot_grant_turbo_change(self):
        self.c.trials.approve('Balanced')
        with self.assertRaisesRegex(ValueError, 'exact'):
            self.session().request(dict(self.balanced, op='apply', disable_turbo=True), True)
        self.assertTrue(self.turbo.enabled())
        self.assertFalse(self.io.log)

    def test_preexisting_limit_stays_disabled(self):
        self.turbo.allowed = False
        with patch.object(self.turbo, 'set_enabled') as write:
            self.c.request(dict(self.balanced, disable_turbo=True), True)
            self.advance(4, 2400)
            self.c.restore()
            write.assert_not_called()

    def test_interrupted_limited_balanced_transition(self):
        cmd = self.trial_limit('Balanced')
        self.c.request(cmd, True)
        self.advance(4, 2400)
        self.assertIn('previous_cpu', self.io.saved())
        self.session().restore()
        self.assertTrue(self.turbo.enabled())
        self.assertFalse(self.session().trials.passed)
        self.assertEqual(self.c.tables(), (core.CPU, core.GPU))

    def test_limited_fixed_preset_cannot_approve_custom(self):
        self.trial_limit('Steady')
        copy = test_switching.named('Steady')
        del copy['preset']
        with self.assertRaisesRegex(ValueError, 'exact'):
            self.c.request(copy, True)

    def test_multiple_custom_limits_only_for_this_session(self):
        other = dict(self.custom, policy='fixed', cpu=(45,45,*core.CPU[2:]))
        for cmd in (self.custom, other):
            self.c.request(cmd, True)
            self.advance(30)
        for cmd in (self.custom, other):
            self.c.request(dict(cmd, op='apply'), True)
            self.assertTrue(core.park(self.c, True)['original'])
            self.assertEqual(len(core.wake(self.c)['custom_trials']), 2)
            with self.assertRaisesRegex(ValueError, 'exact'):
                self.session().request(dict(cmd, op='apply'), True)
        self.c.request(other, True)
        self.c.restore()
        self.assertEqual(len(self.c.tick()['custom_trials']), 1)
        with self.assertRaisesRegex(ValueError, 'exact'):
            self.c.request(dict(other, op='apply'), True)

    def test_fault_clears_custom_trials(self):
        self.c.request(self.custom, True)
        self.advance(30)
        self.c.request(dict(self.custom, op='apply'), True)
        self.io.mem[0x68] = 255
        self.assertFalse(self.c.tick()['custom_trials'])
        self.assertTrue(self.turbo.enabled())


@unittest.skipUnless(test_close.gi, 'Needs PyGObject')
class MappingTests(unittest.TestCase):
    setUp = test_switching.SwitchTests.setUp
    commands = test_switching.SwitchTests.commands
    settle = test_session_power.PowerEventsTests.settle

    def telemetry(self, source, mode, **extra):
        a = self.a
        a.power = MagicMock()
        a.power.snapshot.return_value = dict(power_source=source, power_profile=mode)
        a.receive(a.proc, dict(self.quiet, **extra))

    def event(self, **kw):
        self.telemetry('Battery', 'balanced', **kw)
        self.telemetry('AC', 'performance', **kw)
        self.assertFalse(self.commands())
        self.a.events.edge.since -= 3
        self.telemetry('AC', 'performance', **kw)

    def test_legacy_power_preferences(self):
        path = self.a.events.path
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(dict(resume=True, switch=True, ac='Steady', battery=KEEP)))
        rules = Rules.load(path)
        self.assertEqual(rules, Rules(True, True, 'Steady', KEEP))
        self.assertFalse(rules.desktop)
        self.assertEqual(rules.startup, LAST)
        for key in ('desktop','limit_balanced','limit_steady','limit_performance'):
            with self.assertRaises(ValueError):
                replace(rules, **{key: 1})

    def test_launch_preview_only_and_fallback(self):
        a = self.a
        a.prefs.save('CAD', [core.CPU, core.GPU], True)
        a.prefs.remember('Steady', False, True)
        for setting, name in ((LAST, 'Steady'), ('Performance', 'Performance'), (CUSTOM+'CAD', 'CAD')):
            a.events.save(Rules(startup=setting))
            fresh = self.gui.DragonBreath(False)
            self.assertEqual(fresh.chosen, name)
            self.assertIsNone(fresh.proc)
            self.assertFalse(fresh.control)
        self.assertTrue(fresh.custom_limit)
        a.prefs.remove('CAD')
        self.assertEqual(self.gui.DragonBreath(False).chosen, 'Quiet')

    def test_simultaneous_events_desktop_wins(self):
        a = self.a
        a.events.rules = Rules(switch=True, desktop=True)
        self.event(validated=['Balanced','Performance'])
        self.assertEqual(self.commands(), [{'op':'restore'}])
        a.receive(a.proc, dict(self.auto, validated=['Balanced','Performance']))
        self.assertEqual(self.commands()[-1]['preset'], 'Performance')

    def test_keep_desktop_falls_back_to_charger(self):
        self.a.events.rules = Rules(switch=True, desktop=True, fast=KEEP)
        self.event(validated=['Balanced'])
        self.assertEqual(self.a.handoff, ('Balanced', 'apply'))

    def test_desktop_switch_requires_matching_turbo_trial(self):
        self.a.events.rules = Rules(desktop=True, limit_performance=True)
        self.event(validated=['Performance'])
        self.assertFalse(self.commands())
        self.assertIn('skipped', self.a.events.note)

    def test_desktop_switch_carries_limit(self):
        a = self.a
        a.events.rules = Rules(desktop=True, limit_performance=True)
        approved = dict(validated=['Performance'], limited_presets=['Performance'])
        self.event(**approved)
        a.receive(a.proc, dict(self.auto, **approved))
        self.assertTrue(self.commands()[-1]['disable_turbo'])

    def test_desktop_change_while_restoring_aborts(self):
        a = self.a
        a.events.rules = Rules(desktop=True)
        self.event(validated=['Performance'])
        a.power.snapshot.return_value['power_profile'] = 'balanced'
        a.receive(a.proc, dict(self.auto, validated=['Performance']))
        self.assertEqual(self.commands(), [{'op':'restore'}])

    def test_missing_mode_recovery_is_a_baseline(self):
        self.a.events.rules = Rules(desktop=True)
        for mode in ('balanced', None, 'performance', 'performance'):
            self.telemetry('AC', mode, validated=['Performance'])
        self.assertFalse(self.commands())
        self.assertIsNone(self.a.events.edge.candidate)

    def test_untested_custom_cannot_borrow_preset(self):
        a = self.a
        a.prefs.save('CAD', core.FIXED_PRESETS['Steady'])
        a.events.rules = Rules(desktop=True, fast=CUSTOM+'CAD')
        self.event(validated=['Steady'], custom_trials=[])
        self.assertFalse(self.commands())

    def test_custom_source_handoff_checks_saved_identity(self):
        a = self.a
        a.prefs.save('CAD', core.FIXED_PRESETS['Steady'], True)
        a.events.rules = Rules(switch=True, ac=CUSTOM+'CAD')
        key = core.profiles.custom_key(core.FIXED_PRESETS['Steady'], 'custom-no-turbo')
        self.event(custom_trials=[key])
        a.prefs.remove('CAD')
        a.prefs.save('CAD', core.FIXED_PRESETS['Steady'], False)
        a.receive(a.proc, dict(self.auto, custom_trials=[key]))
        self.assertEqual(self.commands(), [{'op':'restore'}])

    def test_saved_custom_wake_with_same_trial(self):
        a = self.a
        a.receive(a.proc, self.auto)
        pair = [list(row) for row in core.FIXED_PRESETS['Steady']]
        a.prefs.save('CAD', pair, True)
        a.select_target(('CAD', pair, True))
        trials = [core.profiles.custom_key(pair, 'custom-no-turbo')]
        s = dict(self.quiet, custom_trials=trials)
        del s['quiet_floor'], s['quiet_reason']
        a.receive(a.proc, s)
        a.events.rules = Rules(resume=True)
        a.prepare_sleep()
        self.assertEqual(self.commands()[-1]['op'], 'park')
        a.receive(a.proc, dict(self.auto, parked=True, custom_trials=trials))
        self.settle()()
        a.receive(a.proc, dict(self.auto, awake=True, custom_trials=trials))
        cmd = self.commands()[-1]
        self.assertEqual((cmd['op'], cmd['policy']), ('apply','custom-no-turbo'))
        self.assertEqual(cmd['cpu'], pair[0])

    def test_mode_change_on_wake(self):
        a = self.a
        a.events.rules = Rules(resume=True, desktop=True)
        self.telemetry('AC', 'power-saver')
        a.prepare_sleep()
        a.receive(a.proc, dict(self.auto, parked=True))
        a.power.snapshot.return_value['power_profile'] = 'balanced'
        self.settle()()
        a.receive(a.proc, dict(self.auto, awake=True, validated=['Balanced']))
        self.assertEqual(self.commands()[-1]['preset'], 'Balanced')
