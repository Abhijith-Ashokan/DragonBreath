"""Simulate direct starts, steady rotation, coast-down and controller faults."""
import unittest
from unittest.mock import patch

import controller as c
from demo import Dummy


def command(op='test', policy='quiet-stop'):
    return dict(op=op,policy=policy,cpu=c.QUIET_CPU,gpu=c.GPU)


class FanStopTests(unittest.TestCase):
    def setUp(self):
        self.now=0
        self.io=Dummy()
        self.x=c.Controller(self.io,lambda:self.now)
        self.start=self.x.request(command(),True)

    def advance(self,seconds=1,temp=39,rpm=None):
        for _ in range(seconds):
            self.now+=1
            self.io.mem[0x68]=temp
            self.io.rpm(0xcc,self.io.mem[0x72]*60 if rpm is None else rpm)
            state=self.x.tick()
        return state

    def restored(self):
        self.assertFalse(self.x.active)
        self.assertFalse(self.x.pending)
        self.assertIsNone(self.io.saved())
        self.assertEqual(self.io.mem[c.MODE],c.AUTO)
        self.assertEqual(self.x.tables(),(c.CPU,c.GPU))
        self.assertFalse(any(0x8a<=a<0x91 for a,v in self.io.log))

    def trial(self):
        self.assertEqual(self.start['remaining'],120)
        self.assertEqual(self.start['quiet_floor'],0)
        self.assertEqual(self.advance(2)['quiet_floor'],0)
        self.assertEqual(self.advance()['quiet_floor'],31)
        self.assertEqual(self.advance(60)['quiet_floor'],31)
        self.assertEqual(self.advance()['quiet_floor'],0)
        self.advance(4,rpm=1600)
        state=self.advance(52)
        self.assertEqual(state['approved_policy'],'quiet-stop')
        self.assertIn('sampled startup peak',state['notice'])
        self.assertEqual([v for a,v in self.io.log if a==0x72],[31,0])
        self.restored()

    def apply(self):
        self.trial()
        self.io.log.clear()
        return self.x.request(command('apply'),True)

    def test_idle_then_repeated_cycles(self):
        self.assertEqual(self.apply()['quiet_floor'],0)
        self.assertEqual(self.advance(1800,temp=45)['quiet_floor'],0)
        for _ in range(3):
            self.assertEqual(self.advance(4,temp=46)['quiet_floor'],31)
            self.assertEqual(self.advance(60,temp=39)['quiet_floor'],31)
            self.assertEqual(self.advance()['quiet_floor'],0)
            for rpm in (1859,1730,1540,1450,0):
                self.assertEqual(self.advance(temp=38,rpm=rpm)['quiet_floor'],0)
            self.assertEqual(self.advance(100,temp=44)['quiet_floor'],0)
        self.assertEqual([v for a,v in self.io.log if a==0x72],[31,0]*3)
        self.x.restore()
        self.restored()

    def test_cool_interval_must_be_continuous(self):
        self.apply()
        self.advance(4,temp=46)
        self.advance(65,temp=43)
        self.advance(29,temp=41)
        self.advance(temp=42)
        self.assertEqual(self.advance(30,temp=41)['quiet_floor'],31)
        self.assertEqual(self.advance(temp=41)['quiet_floor'],0)

    def test_hotter_steps_override_direct_start(self):
        self.apply()
        self.assertEqual(self.advance(temp=51)['quiet_floor'],31)
        self.assertEqual(self.io.mem[0x73],40)
        self.assertEqual(self.advance(temp=58)['quiet_floor'],47)
        self.assertEqual(self.advance(temp=86)['quiet_floor'],75)
        self.assertEqual(self.advance(30,temp=48)['quiet_floor'],75)
        self.assertEqual(self.advance(temp=48)['quiet_floor'],31)
        self.assertEqual(self.advance(60,temp=42)['quiet_floor'],31)

    def test_no_start_from_rest(self):
        self.advance(3)
        state=self.advance(5,rpm=0)
        self.assertIn('did not start',state['notice'])
        self.assertIsNone(state['approved'])
        self.restored()

    def test_failure_after_approved_start(self):
        self.apply()
        self.advance(4,temp=46)
        state=self.advance(5,temp=47,rpm=0)
        self.assertIn('did not start',state['notice'])
        self.assertIsNone(state['approved'])
        self.restored()

    def test_lost_rotation(self):
        self.advance(15)
        state=self.advance(rpm=0)
        self.assertIn('unexpected CPU speed',state['notice'])
        self.restored()

    def test_never_at_rest(self):
        result=self.advance(35,rpm=1800)
        self.assertIn('stopped CPU fan',result['notice'])
        self.assertFalse(any(a==0x72 for a,_ in self.io.log))
        self.restored()

    def test_failed_release(self):
        self.advance(64)
        result=self.advance(56,rpm=1800)
        self.assertIn('Return to 0 RPM unconfirmed',result['notice'])
        self.assertIsNone(result['approved'])
        self.restored()

    def test_no_approval_for_unstable_low_speed(self):
        self.advance(3)
        self.advance(61,rpm=2400)
        result=self.advance(56)
        self.assertIn('stable 31%',result['notice'])
        self.assertIsNone(result['approved'])
        self.restored()

    def test_trial_does_not_authorize_fixed_curves(self):
        self.trial()
        with self.assertRaises(ValueError):
            self.x.start(dict(command('apply','fixed'),cpu=c.CPU))
        self.restored()

    def test_explain_sustained_52_degree_hold(self):
        self.x.restore()
        self.x.request(command('apply'),True)
        self.assertIn('above 50 °C',self.advance(6,temp=52)['quiet_reason'])
        self.assertIn('10 s more',self.advance(temp=38)['quiet_reason'])
        self.assertIn('1 s more',self.advance(9,temp=38)['quiet_reason'])
        self.assertEqual(self.advance(temp=38)['quiet_floor'],31)
        self.assertEqual(self.advance(45,temp=38)['quiet_floor'],0)

    def test_needs_cool_trial(self):
        self.x.restore()
        for addr,temp in ((0x68,46),(0x80,45)):
            self.io.mem[addr]=temp
            with self.assertRaises(ValueError):
                self.x.request(command(),True)
            self.io.mem[addr]=39
        self.restored()

    def test_abort_when_hot_before_start(self):
        self.advance(2)
        result=self.advance(temp=48)
        self.assertFalse(result['approved'])
        self.assertNotIn((0x72,31),self.io.log)
        self.restored()

    def test_warming_during_stop_save(self):
        self.advance(63)
        normal=self.io.save
        def warm(record):
            normal(record)
            self.io.mem[0x68]=46
        with patch.object(self.io,'save',warm):
            self.assertEqual(self.advance()['quiet_floor'],31)
        self.assertEqual(self.advance(30)['quiet_floor'],31)
        self.assertEqual(self.advance()['quiet_floor'],0)
        self.x.restore()
        self.restored()

    def test_recover_after_stop_write_interruption(self):
        self.advance(63)
        normal=self.io.put
        def crash(a,v):
            normal(a,v)
            raise SystemExit
        with patch.object(self.io,'put',crash), self.assertRaises(SystemExit):
            self.advance()
        self.x=c.Controller(self.io)
        self.assertTrue(self.x.pending)
        self.x.restore()
        self.restored()

    def test_loss_of_heartbeat(self):
        self.advance(10)
        with patch.object(c.select,'select',return_value=([],[],[])),patch.object(c.os,'set_blocking'):
            c.serve(self.x,True)
        self.restored()


class DirectQuietTests(unittest.TestCase):
    def setUp(self):
        self.io=Dummy()
        self.now=0
        self.x=c.Controller(self.io,lambda:self.now)

    def test_direct_quiet_variants_without_approval(self):
        for name,initial in [('quiet-stop',0),('quiet',40)]:
            state=self.x.request(command('apply',name),True)
            self.assertIsNone(state['approved'])
            self.assertEqual(state['active'],'apply')
            self.assertEqual(state['quiet_floor'],initial)
            self.assertEqual(state['remaining'],0)
            self.assertTrue(self.x.request({'op':'restore'},True)['restored_application'])
            self.assertFalse(self.x.request({'op':'restore'},True)['restored_application'])

    def test_direct_start_failure_restores(self):
        self.io.mem[0x68]=46
        state=self.x.request(command('apply'),True)
        self.assertEqual(state['quiet_floor'],0)
        for self.now in range(1,8):
            state=self.x.tick()
            self.assertEqual(state['quiet_floor'],0 if self.now < 3 else 31)
        self.now=8
        state=self.x.tick()
        self.assertEqual(state['mode'],c.AUTO)
        self.assertTrue(state['original'])
        self.assertIn('did not start',state['notice'])
        self.assertIsNone(self.io.saved())

    def test_exact_profiles_only(self):
        for policy in ('quiet-stop','quiet'):
            for change in (dict(cpu=c.CPU),dict(cpu=(31,41)+c.CPU[2:]),
                           dict(gpu=(53,)+c.GPU[1:]),dict(policy='fixed',cpu=c.CPU)):
                with self.assertRaises(ValueError):
                    self.x.request(dict(command('apply',policy),**change),True)
        self.assertFalse(self.io.log)

    def test_prerequisites_still_apply(self):
        with self.assertRaises(ValueError):
            self.x.request(command('apply'),False)
        for reg,value in ((0x68,70),(0x80,65),(0x68,0),(c.BOOST,128),
                          (c.MODE,c.ADV),(0x72,40),(0x8a,53),(0xa0,0)):
            original=self.io.mem[reg]
            self.io.mem[reg]=value
            with self.assertRaises(ValueError):
                self.x.request(command('apply'),True)
            self.io.mem[reg]=original
        self.assertFalse(self.io.log)
        self.assertIsNone(self.io.saved())
