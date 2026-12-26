"""Simulated GL63, deterministic boot clock. Never opens an EC device."""
import unittest
from unittest.mock import patch

import controller as c
from demo import Dummy


def quiet(op='test'):
    return dict(op=op,policy='quiet',cpu=c.QUIET_CPU,gpu=c.GPU)


class Timing(unittest.TestCase):
    def test_warm_steps_still_fall_after_30_seconds(self):
        q=c.QuietPolicy()
        q.confirmed=True
        for t,temp,floor in [(0,58,47),(1,65,54),(2,60,54),(15,65,54),
                             (16,64,54),(30,58,54),(40,57,54),(45,57,54),
                             (46,57,47),(69,57,47),(70,57,40),(71,50,40),
                             (100,49,40),(101,50,31),(102,79,68)]:
            self.assertEqual(q.update(temp,t),floor,(t,temp))

    def test_all_overlays_valid(self):
        for v in (*c.CPU,31):
            row=c.quiet_curve(v)
            self.assertEqual(c.quiet_record(row),row)
            self.assertEqual(row[0],v)
            self.assertTrue(all(b>=a for a,b in zip(c.CPU,row)))
        for v in (30,32,31.0,True):
            with self.assertRaises(ValueError):
                c.quiet_record((v,)+c.CPU[1:])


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
        state=self.x.request(quiet(),True)
        self.assertEqual(state['remaining'],90)
        self.assertEqual(state['quiet_floor'],40)
        for t in range(1,90):
            state=self.sample(t,40,2366 if t<=4 else 1859)
            self.assertEqual(state['quiet_floor'],40 if t<4 else 31)
        result=self.sample(90,rpm=1859)
        self.original()
        self.assertEqual(result['approved_policy'],'quiet')
        self.assertNotIn('quiet_floor',result)

    def test_trial_and_apply(self):
        self.trial()
        self.assertEqual(self.x.request(quiet('apply'),True)['quiet_floor'],40)
        for t in range(91,94):
            s=self.sample(t)
        self.assertEqual(s['quiet_floor'],31)
        saved=self.io.log[:]
        for t in range(94,3700):
            s=self.sample(t,36+t%15,1859)
            self.assertEqual(s['quiet_floor'],31)
        self.assertEqual(self.io.log,saved)
        self.assertEqual(self.sample(3700,51)['quiet_floor'],31)
        self.assertEqual(self.io.mem[0x73],40)
        self.assertEqual(self.sample(3701,61)['quiet_floor'],47)
        for t in range(3702,3707):
            self.assertEqual(self.sample(t)['quiet_floor'],47)
        self.assertEqual(self.sample(3707)['quiet_floor'],31)
        self.x.restore()
        self.original()

    def test_policy_identity(self):
        self.trial()
        for policy in ('fixed','quiet'):
            with self.assertRaises(ValueError):
                self.x.start(dict(quiet('apply'),cpu=c.CPU,policy=policy))
        with self.assertRaises(ValueError):
            self.x.start(dict(quiet('apply'),policy='fixed'))
        self.x.start(dict(quiet(),policy='fixed',cpu=c.CPU))
        self.sample(120,rpm=0)
        with self.assertRaises(ValueError):
            self.x.start(dict(quiet('apply'),policy='fixed',cpu=(40,)+c.CPU[1:]))
        self.original()

    def test_startup_needs_sustained_rotation(self):
        self.x.request(quiet(),True)
        for t,r in enumerate([2000,1990,0,1800,1900,1900],1):
            self.assertEqual(self.sample(t,rpm=r)['quiet_floor'],40)
        self.assertEqual(self.sample(7,rpm=1890)['quiet_floor'],31)
        self.x.restore()
        self.original()

    def test_stalled_start(self):
        self.x.request(quiet(),True)
        for t in range(1,9):
            state=self.sample(t,rpm=0)
        self.assertIn('missing',state['notice'])
        self.assertNotIn((0x72,31),self.io.log)
        self.original()

    def test_no_retry_after_stall_or_low_rotation(self):
        for rpm in (0,1390,7000):
            self.setUp()
            self.x.request(quiet(),True)
            for t in range(1,6):
                self.sample(t)
            state=self.sample(6,rpm=rpm)
            self.assertIn('unexpected CPU speed',state['notice'])
            self.assertIsNone(self.x.approved)
            self.assertEqual(self.io.log.count((0x72,40)),1)
            self.original()

    def test_firmware_ignores_request(self):
        self.x.request(quiet(),True)
        for t in range(1,91):
            state=self.sample(t,rpm=2400)
        self.assertIn('could not verify',state['notice'])
        self.assertIsNone(self.x.approved)
        self.original()

    def test_unstable_speed_not_approved(self):
        self.x.request(quiet(),True)
        for t in range(1,91):
            self.sample(t,rpm=1700 if t%2 else 2150)
        self.assertIsNone(self.x.approved)
        self.original()

    def test_late_instability_invalidates_earlier_window(self):
        self.x.request(quiet(),True)
        for t in range(1,91):
            self.sample(t,rpm=1859 if t<75 else 2400)
        self.assertIsNone(self.x.approved)
        self.original()

    def test_hot_steps_still_operate(self):
        self.x.request(quiet(),True)
        for t,temp,request in [(1,79,68),(2,80,68),(3,85,68),(4,86,75)]:
            s=self.sample(t,temp)
            self.assertEqual(s['quiet_floor'],request)
            self.assertEqual(bool(s['warning']),temp>=80)
        self.x.restore()
        self.original()

    def test_gap_cannot_grant_approval(self):
        self.x.request(quiet(),True)
        self.assertIn('interrupted',self.sample(90,rpm=1859)['notice'])
        self.assertIsNone(self.x.approved)
        self.original()

    def test_legacy_recovery(self):
        self.io.mem[c.MODE]=c.ADV
        self.io.mem[0x72]=40
        self.io.save(dict(kind='apply',cpu=c.CPU,previous_cpu=c.quiet_curve(40),gpu=c.GPU))
        self.x=c.Controller(self.io)
        self.x.restore()
        self.original()

    def test_recover_31_after_interrupt(self):
        self.x.request(quiet(),True)
        for t in range(1,6):
            self.sample(t)
        self.assertEqual(self.io.mem[0x72],31)
        self.x=c.Controller(self.io)
        self.assertTrue(self.x.pending)
        self.x.restore()
        self.original()

    def test_warm_sample_while_preparing_idle(self):
        self.x.request(quiet(),True)
        for t in range(1,4):
            self.sample(t)
        save=self.io.save
        def warm(record):
            save(record)
            self.io.mem[0x68]=54
        with patch.object(self.io,'save',warm):
            self.sample(4)
        self.assertNotIn((0x72,31),self.io.log)
        self.x.restore()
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
        self.assertEqual(self.io.log[-4:],[(0x72,31),(0x73,40),(0x74,47),(0x75,54)])
        self.x.restore()
        self.original()

    def test_hot_or_external_mode(self):
        for addr,value in [(0x68,255),(0x80,255),(0x80,0),(c.MODE,c.AUTO)]:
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
                    for t in range(2,32):
                        self.sample(t)
                normal=self.io.put
                count=len(self.io.log)
                def interrupted(a,v):
                    normal(a,v)
                    if len(self.io.log)-count==position:
                        raise SystemExit
                with patch.object(self.io,'put',interrupted), self.assertRaises(SystemExit):
                    self.sample(32 if falling else 1,40 if falling else 72)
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
