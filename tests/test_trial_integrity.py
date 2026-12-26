"""Simulate changes between the initial poll, journal save and first write."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import controller as core
from demo import Dummy, SimTurbo


class TrialIntegrity(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.ec = Dummy()
        self.ec.rpm(0xcc, 1850)
        self.ec.rpm(0xca, 3000)
        self.t = 0
        self.c = core.Controller(self.ec, lambda: self.t, turbo=SimTurbo(),
                                 trials=core.PresetTrials(self.root))

    def advance(self, seconds):
        for _ in range(seconds):
            self.t += 1
            reply = self.c.tick()
        return reply

    def set_byte(self, address, value):
        def change():
            self.ec.mem[address] = value
        return change

    def during_save(self, change):
        save = self.ec.save

        def inject(record):
            save(record)
            if record:
                change()

        return patch.object(self.ec, 'save', side_effect=inject)

    def test_hot_secondary_read_invalidates_custom_trial(self):
        cmd = dict(op='test', cpu=core.CPU, gpu=core.GPU, holds=[15, 0])
        self.c.request(cmd, True)
        self.ec.mem[0x68] = 53
        with self.during_save(self.set_byte(0x68, 80)):
            self.assertEqual(self.advance(1)['active'], 'test')
        self.ec.mem[0x68] = 40
        result = self.advance(29)
        self.assertTrue(result['original'])
        self.assertEqual(result['end_reason'], 'temperature_limit')
        self.assertFalse(result['custom_trials'])
        with self.assertRaisesRegex(ValueError, 'exact'):
            self.c.request(dict(cmd, op='apply'), True)

    def test_secondary_gpu_heat_checks_balanced_receipt_across_restarts(self):
        cmd = dict(op='test', policy='balanced', preset='Balanced',
                   cpu=core.QUIET_CPU, gpu=core.GPU)
        for temp in (74, 75, 76):
            with self.subTest(temp=temp):
                self.c.request(cmd, True)
                with self.during_save(self.set_byte(0x80, temp)):
                    self.assertEqual(self.advance(3)['quiet_floor'], 31)
                self.assertEqual(self.ec.mem[0x80], temp)
                self.ec.mem[0x80] = 38
                result = self.advance(87)
                self.assertTrue(result['original'])
                self.assertEqual(result['end_reason'], 'completed' if temp < 75 else 'temperature_limit')
                self.assertEqual('Balanced' in result['validated'], temp < 75)
                self.assertEqual(core.PresetTrials(self.root).matches('Balanced', False), temp < 75)

    def test_legacy_balanced_receipts_require_retest_only_for_balanced(self):
        trials = self.c.trials
        trials.approve('Steady')
        trials.approve('Performance', True)
        profile = core.profiles.BALANCED
        old = [1, core.FW.decode(), core.CPU_T, core.GPU_T, 'Balanced',
               profile.pair, profile.policy, profile.trial_seconds]
        for receipt in (old, [2, 'disable_turbo', old]):
            trials.path('Balanced').write_text(json.dumps(receipt))
            fresh = core.PresetTrials(self.root)
            self.assertNotIn('Balanced', fresh.passed)
            self.assertTrue(fresh.matches('Steady', False))
            self.assertTrue(fresh.matches('Performance', True))

    def test_turbo_fault_clears_previous_custom_approvals(self):
        cmd = dict(op='test', policy='fixed', cpu=core.CPU, gpu=core.GPU)
        self.c.request(cmd, True)
        self.assertEqual(len(self.advance(30)['custom_trials']), 1)
        self.c.request(dict(cmd, policy='custom-no-turbo'), True)
        self.c.turbo.allowed = True
        result = self.advance(30)
        self.assertEqual(result['end_reason'], 'controller_fault')
        self.assertTrue(result['original'])
        self.assertFalse(result['custom_trials'])
        with self.assertRaisesRegex(ValueError, 'exact'):
            self.c.request(dict(cmd, op='apply'), True)

    def rejected_calibration(self, cmd, change):
        with self.during_save(change), self.assertRaises(ValueError):
            self.c.request(cmd, True)
        self.assertFalse(self.ec.log)
        self.assertIsNone(self.ec.saved())
        self.assertFalse(self.c.pending or self.c.active or self.c.changed)

    def test_calibration_start_still_requires_below_45(self):
        for address in (0x68, 0x80):
            for value in (45, 48, 0):
                with self.subTest(address=address, value=value):
                    self.rejected_calibration(dict(op='calibrate'),
                                              self.set_byte(address, value))
                    self.ec.mem[address] = 40

    def test_gpu_calibration_start_rechecks_after_journal(self):
        for address in (0x68, 0x80):
            for value in (45, 55):
                with self.subTest(address=address, value=value):
                    self.rejected_calibration(dict(op='calibrate', fan='gpu'),
                                              self.set_byte(address, value))
                    self.ec.mem[address] = 40
        self.assertEqual(self.ec.mem[core.MODE], core.AUTO)

    def test_calibration_never_overwrites_external_changes_during_save(self):
        for addr, value in ((core.MODE, core.ADV), (core.BOOST, 128), (0x72, 42), (0x8a, 57)):
            before = self.ec.mem[addr]
            self.rejected_calibration(dict(op='calibrate'),
                                      self.set_byte(addr, value))
            self.assertEqual(self.ec.mem[addr], value)
            self.ec.mem[addr] = before

    def test_slow_save_aborts_before_first_write(self):
        self.rejected_calibration(dict(op='calibrate'), lambda: setattr(self, 't', 4))
