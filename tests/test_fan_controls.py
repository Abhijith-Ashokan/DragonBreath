"""Experimental operations must fail closed, including a partial dual-table update."""
import unittest
from unittest.mock import patch

import controller as core
from demo import Dummy, SimTurbo


class FanControls(unittest.TestCase):
    def setUp(self):
        self.ec = Dummy()
        self.turbo = SimTurbo()
        self.t = 0
        self.c = core.Controller(self.ec, lambda: self.t, turbo=self.turbo)
        self.cal = dict(op='calibrate', fan='gpu')
        self.pair = dict(op='test', cpu=core.CPU, gpu=core.GPU, holds=[15, 30])

    def tick(self, n=1):
        for _ in range(n):
            self.t += 1
            reply = self.c.tick()
        return reply

    def automatic(self):
        self.assertEqual(self.c.tables(), (core.CPU, core.GPU))
        self.assertEqual(self.ec.mem[core.MODE], core.AUTO)
        self.assertIsNone(self.ec.saved())
        self.assertTrue(self.turbo.enabled())

    def warm(self):
        self.ec.rpm(0xcc, 2800)
        self.ec.rpm(0xca, 3600)
        self.ec.mem[0x68], self.ec.mem[0x80] = 60, 63

    def test_explicit_control_required(self):
        for cmd in (self.cal, self.pair):
            with self.assertRaises(ValueError):
                self.c.request(cmd, False)
        for cmd in (dict(self.cal, speed=30), dict(self.cal, fan='cpu'), dict(self.cal, policy='quiet'),
                    dict(self.pair, holds=[True,0]), dict(self.pair, holds=[1,15]),
                    dict(self.pair, holds=[30]), dict(self.pair, policy='quiet', cpu=core.QUIET_CPU),
                    dict(self.pair, preset='Steady', cpu=core.FIXED_PRESETS['Steady'][0])):
            with self.assertRaises(ValueError):
                self.c.request(cmd, True)
        self.assertFalse(self.ec.log)
        self.automatic()

    def test_gpu_steps_only_raise_stock_and_never_approve(self):
        self.c.request(self.cal, True)
        for duty in (53,59,65):
            self.assertEqual(self.c.tables()[0], core.CPU)
            self.assertEqual(self.c.tables()[1], tuple(max(duty,n) for n in core.GPU))
            self.ec.rpm(0xca, duty*55)
            row = self.tick(20)
            self.assertEqual(row['calibration']['rows'][-1]['speed'], duty)
        self.assertEqual(row['calibration']['chip'], 'GPU')
        self.assertFalse(row['active'] or row['custom_trials'] or row['approved'])
        self.automatic()

    def test_gpu_never_spins_and_cpu_does(self):
        self.ec.rpm(0xcc, 2100)
        self.c.request(self.cal, True)
        self.assertIn('GPU fan stopped', self.tick(6)['notice'])
        self.automatic()

    def test_gpu_calibration_heat_and_partial_history(self):
        self.ec.rpm(0xca, 3000)
        self.c.request(self.cal, True)
        self.tick(20)
        self.ec.mem[0x68] = 50
        out = self.tick()
        self.assertEqual(len(out['calibration']['rows']), 1)
        self.assertIn('temperature',out['notice'])
        self.automatic()

    def test_interrupted_gpu_step_can_recover_mixed_bytes(self):
        self.ec.rpm(0xca, 3000)
        self.c.request(self.cal, True)
        self.tick(20)
        self.ec.mem[0x8a] = 53
        core.Controller(self.ec).restore()
        self.automatic()

    def test_dual_hold_releases_independently_no_repeated_writes(self):
        self.warm()
        state = self.c.request(self.pair, True)
        self.assertEqual(state['held_minimum'], [47,59])
        writes = self.ec.log[:]
        self.tick(3)
        self.ec.mem[0x68] = self.ec.mem[0x80] = 40
        self.assertEqual(self.tick(15)['held_minimum'], [47,59])
        self.assertEqual(writes, self.ec.log)
        self.assertEqual(self.tick()['held_minimum'], [0,59])
        self.c.restore()
        self.automatic()

    def test_no_reuse_across_timer_or_turbo_changes(self):
        self.c.request(self.pair, True)
        self.assertEqual(self.tick(30)['end_reason'], 'completed')
        apply = dict(self.pair, op='apply')
        for cmd in (dict(apply, holds=[0,0]), dict(apply, holds=[30,15]),
                    dict(apply, policy='custom-no-turbo')):
            with self.assertRaisesRegex(ValueError, 'exact'):
                self.c.request(cmd, True)
        self.c.request(apply, True)
        self.warm()
        self.assertEqual(self.tick()['held_minimum'], [47,59])
        self.ec.mem[0x68] = self.ec.mem[0x80] = 40
        self.tick(30)
        self.assertEqual(self.tick()['held_minimum'], [0,0])
        with self.assertRaises(ValueError):
            core.park(self.c, True)
        self.c.restore()
        self.automatic()

    def test_hotter_steps_preserved_when_only_gpu_held(self):
        self.warm()
        self.c.request(dict(self.pair, holds=[0,15]), True)
        self.assertEqual(self.c.tables()[0], core.CPU)
        self.ec.mem[0x80] = 81
        self.assertTrue(self.tick()['warning'])
        self.assertEqual(self.c.tables()[1], (83,)*7)
        self.ec.mem[0x80] = 58
        self.tick(16)
        self.assertEqual(self.c.tables()[1][0], 53)
        self.c.restore()
        self.automatic()

    def test_renew_heat_while_saving_never_lowers_request(self):
        self.warm()
        self.c.request(self.pair, True)
        self.ec.mem[0x68] = 40
        self.tick(15)
        with patch.object(self.ec, 'save', side_effect=lambda data: setattr(self.ec,'record',data) or self.warm()):
            self.assertEqual(self.tick()['held_minimum'], [47,59])
        self.c.restore()
        self.automatic()

    def test_partial_dual_write_failure_restores_turbo_and_both_tables(self):
        self.c.request(dict(self.pair,policy='custom-no-turbo'), True)
        self.assertFalse(self.turbo.enabled())
        self.warm()
        put = self.ec.put
        def fail(addr,value):
            if addr==0x8a and value==59:
                raise OSError('simulated error')
            put(addr,value)
        with patch.object(self.ec,'put',side_effect=fail), self.assertRaises(OSError):
            self.tick()
        self.automatic()

    def test_lost_gpu_rotation_during_hold(self):
        self.warm()
        self.c.request(self.pair, True)
        self.ec.mem[0x80] = 40
        self.ec.rpm(0xca, 0)
        self.assertEqual(self.tick(8)['end_reason'], 'controller_fault')
        self.automatic()

    def test_stale_samples_abort(self):
        self.c.request(self.pair, True)
        self.t += 4
        with self.assertRaisesRegex(ValueError,'interrupted'):
            self.c.tick()
        self.automatic()
