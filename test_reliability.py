"""Regression tests for the 0.4.1 heat handoff and interrupted I/O."""
import ast
import errno
from pathlib import Path
import unittest
from unittest.mock import patch, Mock

import controller as c
from demo import Dummy


def performance():
    source=Path(__file__).with_name('dragonbreath.py').read_text()
    presets=next(n.value for n in ast.parse(source).body
                 if isinstance(n,ast.Assign) and n.targets[0].id=='PROFILES')
    return ast.literal_eval(next(v for k,v in zip(presets.keys,presets.values) if k.value=='Performance'))


class Reliability(unittest.TestCase):
    def setUp(self):
        self.io=Dummy()
        self.io.rpm(0xcc,2450)
        self.io.rpm(0xca,2800)
        self.t=0
        self.x=c.Controller(self.io,lambda:self.t)

    def test_hot_performance_remains_applied(self):
        cpu,gpu=performance()
        self.x.request(dict(op='test',cpu=cpu,gpu=gpu),True)
        self.t=30
        self.x.tick()
        self.x.request(dict(op='apply',cpu=cpu,gpu=gpu),True)
        self.io.log.clear()
        for tc,tg in [(79,74),(80,74),(79,75),(86,81),(90,85),(79,74)]:
            self.io.mem[0x68],self.io.mem[0x80]=tc,tg
            s=self.x.tick()
            self.assertEqual(s['active'],'apply')
            self.assertEqual(s['mode'],c.ADV)
            self.assertEqual(bool(s['warning']),tc>=80 or tg>=75)
            self.assertEqual(self.x.tables(),(tuple(cpu),tuple(gpu)))
        self.assertEqual(self.io.log,[])
        self.io.mem[0x68]=255
        self.assertFalse(self.x.tick()['active'])
        self.assertEqual(self.x.tables(),(c.CPU,c.GPU))

    def test_heat_preserves_boost_but_never_extends_it(self):
        self.x.request(dict(op='boost'),True)
        for t,tc,tg in [(1,80,40),(2,40,75),(59,87,83),(60,86,80)]:
            self.t=t
            self.io.mem[0x68],self.io.mem[0x80]=tc,tg
            self.assertEqual(self.x.tick()['boost'],t<60)

    def test_hot_trial_cannot_grant_approval(self):
        self.x.request(dict(op='test',cpu=c.CPU,gpu=c.GPU),True)
        self.io.mem[0x80]=75
        self.assertTrue(self.x.tick()['warning'])
        self.io.mem[0x80]=38
        self.t=30
        self.assertIsNone(self.x.tick()['approved'])

    def test_gate_checked_even_if_no_writes_needed(self):
        self.x.start(dict(op='test',cpu=c.CPU,gpu=c.GPU))
        self.io.mem[c.MODE]=c.AUTO
        self.io.verify_gate=Mock(side_effect=ValueError('open'))
        with self.assertRaises(ValueError):
            self.x.restore()
        self.assertTrue(self.io.saved())
        self.assertTrue(self.x.pending)

    def test_gate_checked_after_restore(self):
        self.x.start(dict(op='boost'))
        self.io.verify_gate=Mock(side_effect=[None,ValueError('open')])
        with self.assertRaises(ValueError):
            self.x.restore()
        self.assertTrue(self.io.saved())

    def test_retry_only_transient_reads(self):
        hardware=object.__new__(c.Hardware)
        hardware.fd=123
        with patch.object(c.os,'pread',side_effect=[OSError(errno.EIO,'one'),b'',b'Z']) as read:
            self.assertEqual(hardware.get(0x68),b'Z')
            self.assertEqual(read.call_count,3)
        for code,count in ((errno.EIO,3),(errno.EACCES,1)):
            with patch.object(c.os,'pread',side_effect=OSError(code,'failed')) as read:
                with self.assertRaises(OSError):
                    hardware.get(0x68)
                self.assertEqual(read.call_count,count)
