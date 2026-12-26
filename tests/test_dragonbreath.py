import os
import pathlib
import subprocess
import sys
import time
import json
import unittest
from unittest.mock import patch
import controller as c
from demo import Dummy

STEADY=(40,)+c.CPU[1:]
def cmd(op='test',cpu=STEADY,gpu=c.GPU):
    return {'op':op,'cpu':cpu,'gpu':gpu}

class Safety(unittest.TestCase):
    def setUp(self):
        self.t=0
        self.io=Dummy()
        self.io.rpm(0xcc,2300)
        self.x=c.Controller(self.io,lambda:self.t)

    def verify(self):
        self.assertEqual(self.x.tables(),(c.CPU,c.GPU))
        self.assertEqual(self.x.val(c.MODE),c.AUTO)
        self.assertIsNone(self.io.saved())
        self.assertFalse(self.x.changed)
        self.assertFalse(self.x.pending)
        self.assertTrue(all(a in c.ALLOW for a,v in self.io.log))
        self.assertEqual(self.io.mem[0x98]&128,0)

    def test_monitor_only(self):
        for op in ('test','boost','restore','apply'):
            with self.assertRaises(ValueError):
                self.x.request(cmd(op),False)
        s=self.x.request(cmd('read'),False)
        self.assertEqual(s['cpu'],41)
        self.assertEqual(s['gr'],0)
        self.assertAlmostEqual(s['cr'],2300,delta=20)
        self.assertEqual(self.io.log,[])

    def test_firmware_and_thresholds(self):
        for a in (0xa0,0x6a,0x82,0x72,0x8e,0xf4):
            self.io.mem[a]^=1
            with self.assertRaises(ValueError):
                self.x.start(cmd())
            self.io.mem[a]^=1
        self.assertFalse(self.io.log)

    def test_machine(self):
        with patch.object(pathlib.Path,'read_text',return_value='Another model'):
            with self.assertRaises(ValueError):
                c.check_machine()

    def test_limits(self):
        for bad in ([1]*7,[0]*7, [41,40,*c.CPU[2:]], [0,39,*c.CPU[2:]], [0,40,47,54,61,68,101],
                    [0,40,47,54,61,68,80.0],[False,*c.CPU[1:]],[],None):
            with self.assertRaises(ValueError):
                self.x.start(cmd(cpu=bad))
        with self.assertRaises(ValueError):
            self.x.start(cmd(gpu=[40,*c.GPU[1:]]))
        self.assertEqual(self.io.log,[])

    def test_control(self):
        with self.assertRaises(ValueError):
            self.x.start(cmd('apply'))
        self.x.start(cmd())
        self.assertEqual(self.io.log,[(0x72,40),(0xf4,140)])
        self.assertEqual(self.x.tick()['remaining'],30)
        for t in range(1,31):
            self.t=t
            self.x.tick()
        self.assertEqual(self.io.log[-2:],[(0xf4,12),(0x72,0)])
        self.verify()
        with self.assertRaises(ValueError):
            self.x.start(cmd('apply',cpu=c.CPU))
        self.x.start(cmd('apply'))
        self.assertEqual(self.x.tick()['active'],'apply')
        self.x.restore()
        self.verify()

    def test_one_bit_only(self):
        self.io.rpm(0xca,5500)
        self.x.start(cmd('boost'))
        self.assertEqual(self.io.mem[0x98],134)
        self.io.mem[0x98]|=1
        for t in range(61):
            self.t=t
            self.x.tick()
        self.assertEqual(self.io.mem[0x98],7)
        self.verify()

    def test_hot(self):
        self.io.mem[0x68]=75
        with self.assertRaises(ValueError):
            self.x.start(cmd())
        self.io.mem[0x68]=41
        self.x.start(cmd())
        self.io.mem[0x80]=255
        self.assertIn('Temperature',self.x.tick()['notice'])
        self.verify()

    def test_stall(self):
        self.io.rpm(0xcc,0)
        self.x.start(cmd())
        self.t=8
        self.assertIn('missing',self.x.tick()['notice'])
        self.verify()

    def test_interrupted(self):
        self.x.start(cmd())
        other=c.Controller(self.io)
        self.assertTrue(other.pending)
        with self.assertRaises(ValueError):
            other.start(cmd())
        other.restore()
        self.x=other
        self.verify()

    def test_rollback_after_partial_failure(self):
        normal=self.io.put
        for index in range(1,16):
            self.io.log.clear()
            def fail(a,v):
                normal(a,v)
                if len(self.io.log)==index:
                    raise OSError('injected error')
            self.io.put=fail
            with self.assertRaises(OSError):
                self.x.start(cmd(cpu=[100]*7,gpu=[100]*7))
            self.verify()

    def test_external_change(self):
        self.x.start(cmd())
        self.io.mem[0x75]=99
        with self.assertRaises(ValueError):
            self.x.restore()
        self.assertEqual(self.io.mem[0x75],99)
        self.assertEqual(self.io.mem[0xf4],12)
        self.assertTrue(self.io.saved())

    def test_gate_close(self):
        hw=object.__new__(c.Hardware)
        with patch.object(c.hardware,'PARAM') as param, patch.object(os,'open',side_effect=OSError('no access')):
            param.read_text.return_value='N'
            with self.assertRaises(OSError):
                hw.put(0x72,40)
            self.assertEqual([x.args[0] for x in param.write_text.call_args_list],['1','0'])
            with self.assertRaises(ValueError):
                hw.put(0xef,80)

    def test_heartbeat(self):
        self.x.start(cmd())
        with patch.object(c.select,'select',return_value=([],[],[])),patch.object(os,'set_blocking'):
            c.serve(self.x,True)
        self.verify()

    def test_pipe_closed(self):
        self.x.start(cmd())
        with patch.object(c.select,'select',return_value=([0],[],[])),patch.object(os,'set_blocking'),patch.object(os,'read',return_value=b''):
            c.serve(self.x,True)
        self.verify()

    def test_demo(self):
        args=[sys.executable,'-I',str(pathlib.Path(__file__).resolve().parents[1].joinpath('demo.py'))]
        stream=b''.join(json.dumps(cmd(op)).encode()+b'\n' for op in ['read','test','restore','boost','restore'])
        lines=subprocess.run(args,input=stream,stdout=subprocess.PIPE,timeout=4,check=True).stdout.splitlines()
        self.assertEqual([json.loads(l)['active'] for l in lines],['','test','','boost',''])

if __name__=='__main__':
    unittest.main()
