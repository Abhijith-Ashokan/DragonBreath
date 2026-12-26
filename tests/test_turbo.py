"""Quiet power control using a simulated EC and private files only."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import controller as core
from demo import Dummy
from tests.test_quiet import quiet


class TurboTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.turbo = core.IntelTurbo()
        self.turbo.path = Path(tmp.name)/'no_turbo'
        self.turbo.boot = Path(tmp.name)/'boot_id'
        self.turbo.boot.write_text('first-boot\n')
        self.turbo.path.write_text('0\n')
        self.io = Dummy()
        self.now = 0
        self.c = self.session()
        self.cmd = dict(quiet('apply'), disable_turbo=True)

    def session(self):
        return core.Controller(self.io, lambda: self.now, turbo=self.turbo)

    def automatic(self):
        self.assertEqual(self.io.mem[core.MODE], core.AUTO)
        self.assertEqual(self.c.tables(), (core.CPU, core.GPU))
        self.assertIsNone(self.io.saved())

    def test_journal_before_write_and_automatic_before_enable(self):
        writes = []
        setter = self.turbo.set_enabled
        def checked(enabled):
            self.assertEqual(self.io.saved()['restore_turbo_boot'], 'first-boot')
            self.assertEqual(self.io.mem[core.MODE], core.AUTO)
            self.assertEqual(self.c.tables(), (core.CPU, core.GPU))
            setter(enabled)
            writes.append(enabled)
        with patch.object(self.turbo, 'set_enabled', checked):
            for policy in ('quiet-stop','quiet'):
                result = self.c.request(dict(self.cmd, policy=policy), True)
                self.assertIs(result['turbo_enabled'], False)
                for _ in range(3):
                    self.c.tick()
                self.assertEqual(self.turbo.path.read_text(), '1\n')
                self.assertIs(self.c.request({'op':'restore'}, True)['turbo_enabled'], True)
                self.automatic()
        self.assertEqual(writes, [False, True]*2)

    def test_disallowed_requests_cannot_write(self):
        with self.assertRaisesRegex(ValueError,'Read-only'):
            self.c.request(self.cmd,False)
        for cmd in [dict(self.cmd,disable_turbo=v) for v in (1,0,'true',None,[])] + [
                dict(self.cmd,policy='fixed',cpu=core.CPU,op='test'),
                dict(op='boost',disable_turbo=True), dict(op='calibrate',disable_turbo=True),
                dict(self.cmd,cpu=core.CPU)]:
            with self.assertRaises(ValueError):
                self.c.request(cmd,True)
        self.assertTrue(self.c.request({'op':'read'},False)['turbo_enabled'])
        self.automatic()
        self.assertFalse(self.io.log)

    def test_unchanged_when_disabled_before_quiet_or_opted_out(self):
        for initial,requested in [('1',True),('0',False),('1',False)]:
            self.c = self.session()
            self.turbo.path.write_text(initial)
            with patch.object(self.turbo,'set_enabled') as write:
                self.c.request(dict(self.cmd,disable_turbo=requested), True)
                self.assertNotIn('restore_turbo_boot',self.io.saved())
                self.session().restore()
                write.assert_not_called()
            self.assertEqual(self.turbo.path.read_text(),initial)
            self.automatic()

    def test_missing_or_invalid_switch_blocks_only_opted_in_quiet(self):
        self.turbo.path.unlink()
        for value in (None, '2', '', 'invalid'):
            if value is not None:
                self.turbo.path.write_text(value)
            with self.assertRaisesRegex(ValueError,'unavailable'):
                self.c.request(self.cmd,True)
            self.automatic()
            self.assertIsNone(self.c.request(dict(self.cmd,disable_turbo=False),True)['turbo_enabled'])
            self.c.restore()
        self.assertEqual(self.turbo.path.read_text(),'invalid')

    def test_cannot_save_means_no_write(self):
        with patch.object(self.io,'save',side_effect=OSError):
            with self.assertRaises(OSError):
                self.c.request(self.cmd,True)
        self.assertTrue(self.turbo.enabled())
        self.automatic()

    def test_write_refusal_and_readback_mismatch(self):
        with patch.object(Path,'write_text',side_effect=PermissionError):
            with self.assertRaisesRegex(ValueError,'write failed'):
                self.c.request(self.cmd,True)
        self.automatic()
        with patch.object(Path,'write_text',return_value=2):
            with self.assertRaisesRegex(ValueError,'readback failed'):
                self.c.request(self.cmd,True)
        self.assertTrue(self.turbo.enabled())
        self.automatic()

    def test_ec_failure_rolls_back_turbo(self):
        put = self.io.put
        def fail(addr,value):
            if addr == core.MODE and value == core.ADV:
                raise ValueError('EC failure')
            put(addr,value)
        with patch.object(self.io,'put',fail), self.assertRaisesRegex(ValueError,'EC failure'):
            self.c.request(self.cmd,True)
        self.assertTrue(self.turbo.enabled())
        self.automatic()

    def test_interrupted_after_transition_recovers_in_new_process(self):
        self.c.request(dict(self.cmd,policy='quiet-stop'),True)
        self.now = 1
        self.io.mem[0x68] = 53
        self.assertEqual(self.c.tick()['quiet_floor'],31)
        self.assertIn('previous_cpu',self.io.saved())
        self.assertFalse(self.turbo.enabled())
        fresh = self.session()
        self.assertTrue(fresh.pending)
        fresh.restore()
        self.automatic()
        self.assertTrue(self.turbo.enabled())

    def test_reboot_does_not_restore_stale_power_setting(self):
        self.c.request(self.cmd,True)
        self.turbo.boot.write_text('another-boot')
        self.session().restore()
        self.assertFalse(self.turbo.enabled())
        self.automatic()

    def test_unavailable_at_restore_retries_after_fan_restoration(self):
        self.c.request(self.cmd,True)
        self.turbo.path.unlink()
        with self.assertRaisesRegex(ValueError,'Retry recovery'):
            self.c.restore()
        self.assertEqual(self.io.mem[core.MODE],core.AUTO)
        self.assertTrue(self.c.pending)
        self.turbo.path.write_text('1')
        self.session().restore()
        self.assertTrue(self.turbo.enabled())
        self.automatic()

    def test_external_change_keeps_cooling_and_relinquishes_ownership(self):
        self.c.request(self.cmd,True)
        self.turbo.path.write_text('0')
        s = self.c.tick()
        self.assertIn('Turbo Boost',s['warning'])
        self.assertEqual(s['active'],'apply')
        self.assertTrue(s['turbo_enabled'])
        self.turbo.path.write_text('1')
        self.c.restore()
        self.assertFalse(self.turbo.enabled())
        self.automatic()

    def test_sensor_fault_restores_turbo(self):
        self.c.request(self.cmd,True)
        self.io.mem[0x68] = 255
        self.assertTrue(self.c.tick()['turbo_enabled'])
        self.automatic()

    def test_completed_trial_restores_turbo(self):
        self.c.request(dict(self.cmd,op='test'),True)
        for i in range(1,91):
            self.now = i
            self.io.rpm(0xcc,2366 if i<=4 else 1859)
            sample = self.c.tick()
            self.assertEqual(sample['turbo_enabled'], i==90)
        self.assertEqual(sample['approved_policy'],'quiet')
        self.automatic()

    def test_pipe_loss_and_timeout_restore_turbo(self):
        for ready in ([],[0]):
            self.c.request(self.cmd, True)
            with patch.object(core.os,'set_blocking'), patch.object(core.select,'select',return_value=(ready,[],[])), \
                    patch.object(core.os,'read',return_value=b''):
                core.serve(self.c,True)
            self.assertTrue(self.turbo.enabled())
            self.automatic()
