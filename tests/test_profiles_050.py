"""Profile identity, recovery and display checks. No hardware or system Turbo access."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import controller as core
from demo import Dummy, SimTurbo
from desktop.preferences import Preferences
from desktop.plots import curve_tip, sample_index, sample_tip, time_ticks


class Profiles(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.io = Dummy()
        self.turbo = SimTurbo()
        self.now = 0
        self.c = self.session()
        self.balanced = dict(op='test', policy='balanced', preset='Balanced',
                             cpu=core.QUIET_CPU, gpu=core.GPU)
        self.custom = dict(op='test', policy='custom-no-turbo',
                           cpu=core.CPU, gpu=core.GPU)

    def session(self):
        return core.Controller(self.io, lambda: self.now, turbo=self.turbo,
                               trials=core.PresetTrials(self.root))

    def advance(self, seconds, rpm=1859, temp=37):
        self.io.rpm(0xcc, rpm)
        self.io.mem[0x68] = temp
        for _ in range(seconds):
            self.now += 1
            reply = self.c.tick()
        return reply

    def trial(self):
        state = self.c.request(self.balanced, True)
        self.assertEqual((state['quiet_floor'], state['remaining']), (40, 90))
        self.assertEqual(self.advance(4, 2366)['quiet_floor'], 31)
        self.assertEqual(self.advance(85)['remaining'], 1)
        result = self.advance(1)
        self.assertTrue(result['original'])
        self.assertEqual(result['validated'], ['Balanced'])
        self.assertEqual(result['approved_policy'], 'balanced')
        self.assertIsNone(self.io.saved())

    def test_trial_separate_from_quiet_and_immutable(self):
        self.c.approved, self.c.approved_policy = (core.QUIET_CPU, core.GPU), 'quiet'
        for change in (dict(op='apply'), dict(cpu=core.CPU), dict(preset=None),
                       dict(policy='fixed'), dict(policy='quiet'), dict(disable_turbo=1),
                       dict(preset='Performance'), dict(gpu=(53,)+core.GPU[1:])):
            with self.assertRaises(ValueError):
                self.c.request(dict(self.balanced, **change), True)
        self.assertFalse(self.io.log)
        self.assertIsNone(self.io.saved())

    def test_balanced_restarts_preserves_turbo_and_higher_steps(self):
        with patch.object(self.turbo, 'set_enabled') as write:
            self.trial()
            self.turbo.allowed = False
            self.c = self.session()
            self.c.request(dict(self.balanced, op='apply'), True)
            self.assertEqual(self.advance(4)['quiet_floor'], 31)
            self.assertEqual(self.advance(1, temp=58)['quiet_floor'], 47)
            self.assertEqual(self.advance(1, temp=79)['quiet_floor'], 68)
            self.assertEqual(self.advance(40)['quiet_floor'], 31)
            self.assertEqual(self.c.tables(), (core.QUIET_CPU, core.GPU))
            self.c.restore()
            write.assert_not_called()
        self.assertEqual(self.c.tables(), (core.CPU, core.GPU))

    def test_interrupted_balanced_transition_revokes_receipt(self):
        self.trial()
        self.c.request(dict(self.balanced, op='apply'), True)
        self.advance(4)
        self.assertIn('previous_cpu', self.io.saved())
        self.session().restore()
        self.assertFalse(self.session().trials.passed)
        self.assertEqual(self.c.tables(), (core.CPU, core.GPU))

    def test_missing_rotation_and_aborted_retest(self):
        self.trial()
        self.c.request(self.balanced, True)
        self.assertFalse(self.session().trials.passed)
        state = self.advance(8, rpm=0)
        self.assertTrue(state['original'])
        self.assertIsNone(state['approved'])
        self.assertEqual(state['end_reason'], 'controller_fault')

    def test_custom_approval_binds_both_curves_and_turbo(self):
        self.c.request(self.custom, True)
        self.assertFalse(self.turbo.allowed)
        self.assertEqual(self.advance(30)['approved_policy'], 'custom-no-turbo')
        self.assertTrue(self.turbo.allowed)
        for change in (dict(policy='fixed'), dict(cpu=(40,)+core.CPU[1:]),
                       dict(gpu=(53,)+core.GPU[1:]),dict(preset='Steady')):
            with self.assertRaises(ValueError):
                self.c.request(dict(self.custom, op='apply', **change), True)
        self.assertTrue(self.turbo.allowed)
        self.c.request(dict(self.custom, op='apply'), True)
        self.assertFalse(self.turbo.allowed)
        self.session().restore()
        self.assertTrue(self.turbo.allowed)
        with self.assertRaises(ValueError):
            self.session().request(dict(self.custom, op='apply'), True)

    def test_custom_preserves_external_turbo_and_detects_conflict(self):
        self.turbo.allowed = False
        self.c.request(self.custom, True)
        self.assertNotIn('restore_turbo_boot', self.io.saved())
        self.c.restore()
        self.assertFalse(self.turbo.allowed)
        self.turbo.allowed = True
        self.c.request(self.custom, True)
        self.turbo.allowed = True
        self.assertIn('Custom', self.c.tick()['warning'])
        self.assertNotIn('restore_turbo_boot', self.io.saved())
        self.turbo.allowed = False
        self.c.restore()
        self.assertFalse(self.turbo.allowed)

    def test_custom_requires_valid_curves_and_turbo_support(self):
        self.c.turbo = None
        for change in (dict(op='apply'), dict(cpu=core.QUIET_CPU), dict(op='boost'),
                       dict(disable_turbo=False), {}):
            with self.assertRaises(ValueError):
                self.c.request(dict(self.custom, **change), True)
        self.assertFalse(self.io.log)

    def test_saved_options_preserve_old_pairs_and_name_collisions(self):
        prefs = Preferences(self.root)
        pair = [list(core.CPU), list(core.GPU)]
        prefs.path.parent.mkdir()
        prefs.path.write_text(json.dumps({'Balanced': pair, 'Balanced (custom)': pair}))
        prefs.save('Library', pair, True)
        prefs.save('Study', pair)
        self.assertEqual(prefs.profiles()['Library'], (pair, True))
        self.assertEqual(prefs.profiles()['Balanced (custom 2)'], (pair, False))
        self.assertEqual(prefs.profiles()['Study'], (pair, False))
        for name in ('BALANCED', 'Cooler Boost', 'Automatic'):
            with self.assertRaises(ValueError):
                prefs.save(name, pair)
        prefs.remove('Study')
        self.assertTrue(prefs.profiles()['Library'][1])
        prefs.path.write_text(json.dumps({'Study': dict(curves=pair, disable_turbo=1)}))
        with self.assertRaises(ValueError):
            prefs.profiles()


class PlotTimes(unittest.TestCase):
    def test_empty_slots_and_right_edge(self):
        self.assertIsNone(sample_index(720, 60, 2))
        self.assertIsNone(sample_index(720, 688, 0))
        self.assertEqual(sample_index(720, 688, 2), 1)
        self.assertEqual(sample_index(720, 60, 60), 0)
        self.assertEqual(sample_index(720, 714, 1, mini=True), 0)
        self.assertEqual(sample_index(720, 688, 180, 180), 179)

    def test_irregular_sampling_and_midnight(self):
        start = datetime(2026, 12, 25, 23, 59, 58)
        times = [start + timedelta(seconds=x) for x in (0, 1, 5)]
        self.assertEqual([t for x,t in time_ticks(720, times, 3)],
                         ['23:59:58', '23:59:59', '00:00:03'])
        self.assertEqual(list(time_ticks(720, times, 60)), [(688, '00:00:03')])
        self.assertFalse(list(time_ticks(720, [], 60)))
        tip = sample_tip(times[-1], 40, 1859, None, 0)
        for text in ('2026-12-26', '1,859 RPM', '—', '0 RPM'):
            self.assertIn(text, tip)

    def test_curve_bands(self):
        self.assertIn('51–57 °C', curve_tip(core.CPU, core.CPU_T, 'CPU', 1))
        self.assertIn('83%', curve_tip(core.GPU, core.GPU_T, 'GPU', 6))
