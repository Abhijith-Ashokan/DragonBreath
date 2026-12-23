"""Simulated GL63, deterministic boot clock. Never opens an EC device."""
import unittest
from unittest.mock import patch

import controller as c
from demo import Dummy


def quiet(op='test'):
    return dict(op=op,policy='quiet',cpu=c.CPU,gpu=c.GPU)


class Timing(unittest.TestCase):
    def setUp(self):
        self.q=c.QuietPolicy()
        self.step=self.q.update

    def test_idle_deadband(self):
        for t in (40,43,47,50):
            self.assertEqual(self.step(t,0,t),0)
        self.assertEqual(self.step(51,0,51),40)
        self.assertEqual(self.step(49,2366,52),40)
        self.assertEqual(self.step(43,2366,200),40)
        self.assertEqual(self.step(42,2366,201),40)
        self.assertEqual(self.step(42,2366,261),0)

    def test_detect_low_temperature_start_and_coast(self):
        self.assertEqual(self.step(40,2366,0),40)
        self.assertEqual(self.step(40,2366,119.99),40)
        self.assertEqual(self.step(40,2366,120),0)
        for t,r in enumerate([2390,2287,2100,1800,1498,0],121):
            self.assertEqual(self.step(39,r,t),0)
        self.assertEqual(self.step(40,2366,127),40)

    def test_reacceleration_before_stop(self):
        for t,r in [(0,2366),(120,2366),(121,1600)]:
            self.step(40,r,t)
        self.assertEqual(self.step(40,2150,122),40)

    def test_heat_overrides_coast(self):
        self.step(40,2366,0)
        self.step(40,2366,120)
        self.assertEqual(self.step(65,1800,121),54)

    def test_cool_interval_restarts(self):
        for t,temp in [(0,40),(100,43),(101,42),(160,42),(161,44),(165,39),(224,40)]:
            self.assertEqual(self.step(temp,2300,t),40)
        self.assertEqual(self.step(40,2300,225),0)

    def test_run_clock_waits_for_rotation(self):
        self.step(52,0,0)
        self.step(40,2000,5)
        self.assertEqual(self.step(40,2000,124),40)
        self.assertEqual(self.step(40,2000,125),0)

    def test_each_step_falls_only_after_30_seconds(self):
        for t,temp,floor in [(0,58,47),(1,65,54),(2,60,54),(15,65,54),
                             (16,64,54),(30,58,54),(40,57,54),(45,57,54),
                             (46,57,47),(69,57,47),(70,57,40),(71,79,68)]:
            self.assertEqual(self.step(temp,2400,t),floor,(t,temp))

    def test_all_overlays_valid(self):
        for v in c.CPU:
            row=c.quiet_curve(v)
            self.assertEqual(c.curves(row,c.GPU),(row,c.GPU))
            self.assertEqual(row[0],v)
            self.assertTrue(all(b>=a for a,b in zip(c.CPU,row)))


class QuietController(unittest.TestCase):
    def setUp(self):
        self.io=Dummy()
        self.t=0
        self.x=c.Controller(self.io,lambda:self.t)

    def sample(self,t,temp=40,rpm=2366):
        self.t=t
        self.io.mem[0x68]=temp
        self.io.rpm(0xcc,rpm)
        return self.x.tick()

    def original(self):
        self.assertEqual(self.x.tables(),(c.CPU,c.GPU))
        self.assertEqual(self.io.mem[c.MODE],c.AUTO)
        self.assertIsNone(self.io.saved())
        self.assertFalse(any(0x8a<=a<=0x90 for a,v in self.io.log))

    def trial(self):
        s=self.x.request(quiet(),True)
        self.assertEqual(s['remaining'],180)
        self.assertEqual(s['quiet_floor'],40)
        self.assertEqual(self.sample(1)['quiet_floor'],40)
        self.assertEqual(self.sample(120)['quiet_floor'],40)
        self.assertEqual(self.sample(121)['quiet_floor'],0)
        self.assertEqual(self.sample(179,rpm=0)['active'],'test')
        result=self.sample(180,rpm=0)
        self.original()
        self.assertEqual(result['approved_policy'],'quiet')
        self.assertNotIn('quiet_floor',result)

    def test_trial_and_apply(self):
        self.trial()
        self.assertEqual(self.x.request(quiet('apply'),True)['quiet_floor'],0)
        self.assertEqual(self.sample(182)['quiet_floor'],40)
        self.assertEqual(self.sample(183,61)['quiet_floor'],47)
        self.assertEqual(self.sample(184)['quiet_floor'],47)
        self.assertEqual(self.sample(214)['quiet_floor'],40)
        self.x.restore()
        self.original()

    def test_policy_identity(self):
        self.trial()
        with self.assertRaises(ValueError):
            self.x.start(dict(quiet('apply'),policy='fixed'))
        self.x.start(dict(quiet(),policy='fixed'))
        self.sample(210,rpm=0)
        with self.assertRaises(ValueError):
            self.x.start(quiet('apply'))
        self.original()

    def test_reject_modified_tables_and_unknown_policy(self):
        for change in (dict(cpu=c.quiet_curve(40)),dict(gpu=(53,)+c.GPU[1:]),dict(policy='other')):
            with self.assertRaises(ValueError):
                self.x.request(dict(quiet(),**change),True)
        with self.assertRaises(ValueError):
            self.x.request(quiet(),False)
        self.assertFalse(self.io.log)

    def test_only_write_changes_and_respect_step_order(self):
        self.x.start(quiet())
        self.sample(1,72)
        log=self.io.log[:]
        self.assertEqual(log[-4:],[(0x75,61),(0x74,61),(0x73,61),(0x72,61)])
        for i in range(2,32):
            self.sample(i,40)
        self.assertEqual(log,self.io.log)
        self.sample(32)
        self.assertEqual(self.io.log[-4:],[(0x72,40),(0x73,40),(0x74,47),(0x75,54)])
        self.x.restore()
        self.original()

    def test_stalled_fan(self):
        self.x.start(quiet())
        self.assertIn('missing',self.sample(8,rpm=0)['notice'])
        self.assertIsNone(self.x.approved)
        self.original()

    def test_stall_cannot_be_masked_by_stop_timer(self):
        self.x.start(quiet())
        self.sample(1)
        self.sample(119)
        self.assertEqual(self.sample(121,rpm=0)['quiet_floor'],40)
        self.assertIn('missing',self.sample(127,rpm=0)['notice'])
        self.original()

    def test_unconfirmed_start_at_end(self):
        self.x.start(quiet())
        self.sample(1)
        self.sample(121)
        self.sample(179,51,0)
        self.assertIn('missing',self.sample(180,51,0)['notice'])
        self.assertIsNone(self.x.approved)
        self.original()

    def test_hot_or_external_mode(self):
        for addr,value in [(0x68,80),(0x80,75),(0x80,0),(c.MODE,c.AUTO)]:
            self.x.start(quiet())
            self.sample(1,72)
            self.io.mem[addr]=value
            self.assertFalse(self.x.tick()['active'])
            self.assertIsNone(self.x.approved)
            self.original()
            self.io.mem[0x68]=self.io.mem[0x80]=40

    def test_external_curve_not_overwritten(self):
        self.x.start(quiet())
        self.io.mem[0x73]=99
        with self.assertRaises(ValueError):
            self.sample(2,66)
        self.assertEqual(self.io.mem[0x73],99)
        self.assertEqual(self.io.mem[c.MODE],c.AUTO)
        self.assertTrue(self.io.saved())

    def test_interrupt_in_either_direction(self):
        for falling in (False,True):
            for position in range(1,5):
                self.setUp()
                self.x.start(quiet())
                if falling:
                    self.sample(1,72)
                    self.sample(2)
                normal=self.io.put
                count=len(self.io.log)
                def interrupted(a,v):
                    normal(a,v)
                    if len(self.io.log)-count==position:
                        raise SystemExit
                with patch.object(self.io,'put',interrupted), self.assertRaises(SystemExit):
                    self.sample(32,40 if falling else 72)
                self.x=c.Controller(self.io)
                self.assertTrue(self.x.pending)
                self.x.restore()
                self.original()

    def test_failed_runtime_write_restores(self):
        self.x.start(quiet())
        normal=self.io.put
        def fail(a,v):
            normal(a,v)
            if a==0x74 and v==61:
                raise OSError('injected')
        with patch.object(self.io,'put',fail), self.assertRaises(OSError):
            self.sample(2,72)
        self.original()
        self.assertIsNone(self.x.approved)

    def test_heartbeat_during_raised_step(self):
        self.x.start(quiet())
        self.sample(1,72)
        with patch.object(c.select,'select',return_value=([],[],[])),patch.object(c.os,'set_blocking'):
            c.serve(self.x,True)
        self.original()
