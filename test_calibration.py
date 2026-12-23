"""Simulated firmware and boot clock for supervised calibration."""
import unittest
from unittest.mock import patch

import controller as c
from demo import Dummy


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.t=0
        self.io=Dummy()
        self.x=c.Controller(self.io,lambda:self.t)

    def start(self):
        return self.x.request({'op':'calibrate'},True)

    def read(self,rpm=2350,dt=1):
        self.t+=dt
        self.io.rpm(0xcc,rpm)
        return self.x.request({'op':'read'},True)

    def run_for(self,n,rpm=2350):
        for _ in range(n):
            state=self.read(rpm)
        return state

    def restored(self):
        self.assertIsNone(self.x.active)
        self.assertIsNone(self.x.approved)
        self.assertIsNone(self.x.approved_policy)
        self.assertEqual(self.x.tables(),(c.CPU,c.GPU))
        self.assertEqual(self.io.mem[c.MODE],c.AUTO)
        self.assertIsNone(self.io.saved())
        self.assertFalse(self.x.changed)
        self.assertFalse(self.x.pending)
        self.assertTrue(all(a in (c.MODE,0x72) for a,_ in self.io.log))

    def test_entire_sweep(self):
        self.assertEqual(self.start()['calibration']['speed'],40)
        for i,speed in enumerate(c.CAL_STEPS):
            self.assertEqual(self.io.mem[0x72],speed)
            self.assertEqual(self.x.tables()[0][1:],c.CPU[1:])
            s=self.run_for(20,speed*59)
            rows=s['calibration']['rows']
            self.assertEqual(len(rows),i+1)
            self.assertEqual(rows[-1]['speed'],speed)
            self.assertAlmostEqual(rows[-1]['rpm'],speed*59,delta=20)
        self.assertEqual(self.t,120)
        self.assertIn('complete',s['notice'])
        self.assertIsNone(s['calibration']['speed'])
        self.assertEqual([v for a,v in self.io.log if a==0x72],[40,37,34,31,28,25,0])
        self.restored()
        with self.assertRaises(ValueError):
            self.x.request(dict(op='apply',cpu=(40,)+c.CPU[1:],gpu=c.GPU),True)

    def test_rounded_firmware(self):
        self.start()
        s=self.run_for(120)
        self.assertEqual(len({r['rpm'] for r in s['calibration']['rows']}),1)
        self.restored()

    def test_read_only_and_locked_sequence(self):
        with self.assertRaises(ValueError):
            self.x.request({'op':'calibrate'},False)
        for args in (dict(speed=25),dict(cpu=c.CPU),dict(policy='quiet'),dict(gpu=c.GPU)):
            with self.assertRaises(ValueError):
                self.x.request(dict(op='calibrate',**args),True)
        for step in c.CAL_STEPS[1:]:
            with self.assertRaises(ValueError):
                self.x.request(dict(op='test',cpu=(step,)+c.CPU[1:],gpu=c.GPU),True)
        self.assertEqual(self.io.log,[])

    def test_countdown_does_not_exceed_step_length(self):
        cal=c.Calibration(5.01)
        self.assertEqual(cal.status(5.0,True)['remaining'],20)

    def test_temperature_gate(self):
        for a in (0x68,0x80):
            self.io.mem[a]=45
            with self.assertRaises(ValueError):
                self.start()
            self.io.mem[a]=40
            self.start()
            self.run_for(22)
            self.io.mem[a]=50
            self.assertIn('temperature',self.read()['notice'])
            self.restored()
            self.io.mem[a]=40

    def test_baseline_never_starts(self):
        self.start()
        self.assertEqual(self.run_for(5,0)['active'],'calibrate')
        self.assertIn('stopped',self.read(0)['notice'])
        self.restored()

    def test_too_slow_baseline(self):
        self.start()
        self.assertIn('baseline',self.run_for(20,1650)['notice'])
        self.restored()

    def test_tach_loss_after_start(self):
        self.start()
        self.read()
        self.assertIn('stopped',self.read(0)['notice'])
        self.restored()

    def test_stall_or_large_drop(self):
        for rpm in (0,900,1500,7000):
            self.start()
            self.run_for(20)
            s=self.read(rpm)
            self.assertIn('Stopped at 37%',s['notice'])
            self.assertEqual(len(s['calibration']['rows']),1)
            self.restored()

    def test_noise_and_inverted_response(self):
        self.start()
        self.run_for(35)
        self.read(1900)
        self.assertIn('settle',self.run_for(4)['notice'])
        self.restored()
        self.start()
        self.run_for(20)
        self.assertIn('rose',self.run_for(20,3000)['notice'])
        self.restored()

    def test_gap_and_sparse_readings(self):
        self.start()
        self.assertIn('interrupted',self.read(dt=4)['notice'])
        self.restored()
        self.start()
        for _ in range(10):
            state=self.read(dt=2)
        self.assertIn('Too few',state['notice'])
        self.restored()

    def test_cancel_during_measurement(self):
        self.start()
        self.run_for(55)
        s=self.x.request({'op':'restore'},True)
        self.assertEqual(len(s['calibration']['rows']),2)
        self.assertIsNone(s['calibration']['speed'])
        self.restored()

    def test_heartbeat_drop(self):
        self.start()
        self.run_for(42)
        with patch.object(c.select,'select',return_value=([],[],[])),patch.object(c.os,'set_blocking'):
            c.serve(self.x,True)
        self.restored()

    def test_external_change(self):
        self.start()
        self.run_for(20)
        self.io.mem[c.BOOST]|=128
        self.assertIn('externally',self.read()['notice'])
        self.assertTrue(self.io.mem[c.BOOST]&128)
        self.restored()

    def test_unknown_byte_preserved(self):
        self.start()
        self.run_for(20)
        self.io.mem[0x72]=29
        with self.assertRaises(ValueError):
            self.read()
        self.assertEqual(self.io.mem[0x72],29)
        self.assertEqual(self.io.mem[c.MODE],c.AUTO)
        self.assertTrue(self.io.saved())

    def test_crash_before_or_after_step(self):
        for written in (True,False):
            self.start()
            self.run_for(59)
            original=self.io.put
            def crash(a,v):
                if written:
                    original(a,v)
                raise SystemExit
            with patch.object(self.io,'put',crash),self.assertRaises(SystemExit):
                self.read()
            self.x=c.Controller(self.io,lambda:self.t)
            self.assertTrue(self.x.pending)
            self.x.restore()
            self.restored()

    def test_failed_runtime_write(self):
        self.start()
        self.run_for(19)
        original=self.io.put
        def fail(a,v):
            original(a,v)
            if a==0x72 and v==37:
                raise OSError('injected')
        with patch.object(self.io,'put',fail),self.assertRaises(OSError):
            self.read()
        self.restored()

    def test_sensor_change_during_recovery_save(self):
        self.start()
        self.run_for(19)
        original=self.io.save
        def save(data):
            original(data)
            if data:
                self.io.mem[0x68]=52
        with patch.object(self.io,'save',save),self.assertRaises(ValueError):
            self.read()
        self.assertNotIn((0x72,37),self.io.log)
        self.restored()

    def test_calibration_revokes_prior_approval(self):
        self.x.start(dict(op='test',cpu=c.CPU,gpu=c.GPU))
        self.run_for(30)
        self.assertIsNotNone(self.x.approved)
        self.start()
        self.x.restore()
        self.restored()
