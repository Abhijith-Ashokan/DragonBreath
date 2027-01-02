"""Offline checks for the opt-in GL63 margin. No device access."""
import json
import unittest
from unittest.mock import patch, Mock

import controller as c
from demo import Dummy, SimTurbo
from gl63_control import hardware as hw
from tests.test_quiet import quiet


class ReturnTests(unittest.TestCase):
    def setUp(self):
        self.enter_sleep_patch()
        self.io = Dummy()
        self.io.rpm(0xcc, 2390)
        self.io.mem[0x68] = 43
        self.t = 0
        self.turbo = SimTurbo()
        self.x = self.session()
        self.cmd = dict(quiet('apply'), disable_turbo=True, return_43=True)

    def enter_sleep_patch(self):
        sleeper = patch('gl63_control.recovery.time.sleep')
        self.addCleanup(sleeper.stop)
        self.wait = sleeper.start()

    def session(self):
        return c.Controller(self.io, lambda: self.t, turbo=self.turbo)

    def advance(self, temp=43, seconds=1):
        for _ in range(seconds):
            self.t += 1
            self.io.mem[0x68] = temp
            state = self.x.tick()
        return state

    def start(self):
        first = self.x.request(self.cmd, True)
        self.assertFalse(first['return_43'])
        self.assertEqual(self.io.mem[0x7a], 10)
        state = self.advance(seconds=3)
        self.assertTrue(state['return_43'])
        self.assertEqual(self.io.mem[0x7a], 7)
        self.assertEqual(self.io.mem[0x72], 31)
        self.assertFalse(self.turbo.enabled())
        self.assertEqual(self.io.saved()['kind'], hw.MARGIN_KIND)

    def restored(self):
        self.assertEqual(self.io.mem[c.MODE], c.AUTO)
        self.assertEqual(self.io.mem[c.BOOST], 6)
        self.assertEqual(self.x.tables(), (c.CPU, c.GPU))
        self.x.board.verify_margins()
        self.assertIsNone(self.io.saved())
        self.assertTrue(self.turbo.enabled())

    def test_timed_trial(self):
        self.cmd['op'] = 'test'
        self.start()
        self.io.rpm(0xcc, 1859)
        self.assertEqual(self.advance(seconds=87)['end_reason'], 'completed')
        self.restored()
        self.assertEqual(self.io.log[-3:], [(0x7a,10),(c.MODE,c.AUTO),(0x72,0)])
        self.assertEqual(self.wait.call_count, 2)

    def test_unchanged_when_not_selected(self):
        del self.cmd['return_43']
        self.x.request(self.cmd, True)
        self.advance(seconds=6)
        self.x.restore()
        self.assertFalse(any(a == 0x7a for a, v in self.io.log))
        self.restored()

    def test_invalid_requests(self):
        for changes in (dict(policy='quiet-stop'),dict(disable_turbo=False),
                        dict(policy='balanced',preset='Balanced'),dict(return_43=7),
                        dict(return_43=1),dict(op='boost'),dict(policy='fixed')):
            with self.assertRaises(ValueError):
                self.x.start(dict(self.cmd, **changes))
        self.assertFalse(self.io.log)
        self.restored()

    def test_changed_baseline(self):
        for addr in (0x98,0x7a,0x7f,0x92,0x97):
            self.io.mem[addr] ^= 1
            with self.assertRaises(ValueError):
                self.x.start(self.cmd)
            self.io.mem[addr] ^= 1
        self.assertFalse(self.io.log)
        self.restored()

    def test_warm_start_defers(self):
        self.x.request(self.cmd, True)
        self.assertFalse(self.advance(48, 5)['return_43'])
        self.assertEqual(self.io.mem[0x7a],10)
        self.assertTrue(self.advance(43)['return_43'])
        self.x.restore()
        self.restored()

    def test_hot_hold_updates_keep_recovery(self):
        self.start()
        for temp, floor in [(61,47),(80,68),(87,75)]:
            self.assertEqual(self.advance(temp)['quiet_floor'],floor)
            self.assertEqual(self.io.saved()['kind'],hw.MARGIN_KIND)
            self.assertEqual(self.io.saved()['restore_turbo_boot'],'simulation')
        self.session().restore()
        self.restored()

    def test_interrupt_every_byte(self):
        # Simulate a fresh helper after every possible completed write.
        snapshots = []
        original = self.io.put
        def snapshot(a, v):
            original(a, v)
            snapshots.append((self.io.mem[:],json.loads(json.dumps(self.io.saved())),
                              self.turbo.enabled()))
        self.io.put = snapshot
        self.start()
        self.advance(61)
        self.advance(43, 6)
        self.x.restore()
        self.restored()
        self.io.put = original
        self.assertGreater(len(snapshots), 10)
        for n, (page, journal, turbo) in enumerate(snapshots):
            with self.subTest(write=n):
                self.io.mem, self.io.record = page, journal
                self.turbo.allowed = turbo
                self.session().restore()
                self.restored()

    def test_failure_during_write(self):
        original = self.io.put_margin
        def uncertain(restoring):
            self.assertEqual(self.io.saved()['kind'], hw.MARGIN_KIND)
            original(restoring)
            if not restoring:
                raise OSError('readback interrupted')
        self.io.put_margin = uncertain
        self.x.request(self.cmd,True)
        with self.assertRaises(OSError):
            self.advance(seconds=3)
        self.restored()

    def test_restore_fault_keeps_record(self):
        self.start()
        with patch.object(self.io,'put_margin',side_effect=OSError('EC refused')):
            with self.assertRaises(OSError):
                self.x.restore()
        self.assertIsNotNone(self.io.saved())
        self.assertFalse(self.turbo.enabled())
        self.session().restore()
        self.restored()

    def test_drift_does_not_overwrite_foreign_value(self):
        self.start()
        self.io.mem[0x7a] = 8
        with self.assertRaises(ValueError):
            self.advance()
        self.assertEqual(self.io.mem[0x7a],8)
        self.assertIsNotNone(self.io.saved())
        self.assertFalse(self.turbo.enabled())

    def test_automatic_is_insufficient(self):
        self.start()
        self.io.mem[c.MODE] = c.AUTO
        self.session().restore()
        self.restored()

    def test_gate_closed_on_recovery(self):
        self.start()
        with patch.object(self.io,'verify_gate',side_effect=ValueError('open')):
            with self.assertRaises(ValueError):
                self.session().restore()
        self.assertIsNotNone(self.io.saved())
        self.session().restore()
        self.restored()

    def test_corrupt_record(self):
        self.start()
        journal = self.io.saved()
        before = list(self.io.log)
        for mutation in (dict(operation='boost'),dict(policy='balanced'),
                         dict(previous_cpu=[1]*7),dict(margin=8),dict(cpu=(31,34,*c.CPU[2:]))):
            self.io.record = dict(journal,**mutation)
            with self.assertRaises(ValueError):
                self.session().restore()
            self.assertEqual(before,self.io.log)
        self.io.record = journal
        self.session().restore()
        self.restored()

    def test_unprogrammable_margin(self):
        io = object.__new__(hw.Hardware)
        io._write_byte = Mock()
        io.saved = lambda: None
        with self.assertRaises(ValueError):
            io.put_margin(False)
        with self.assertRaises(ValueError):
            io.put(0x7a,7)
        io.saved = lambda: dict(kind=hw.MARGIN_KIND,policy='quiet')
        io.get = lambda a: bytes([10])
        with self.assertRaises(ValueError):
            io.put_margin(8)
        io._write_byte.assert_not_called()
        io.put_margin(False)
        io._write_byte.assert_called_once_with(0x7a,7)

    def test_turbo_already_disabled(self):
        self.turbo.allowed = False
        self.start()
        self.x.restore()
        self.assertFalse(self.turbo.allowed)
        self.assertIsNone(self.io.saved())

    def test_external_turbo(self):
        self.start()
        self.turbo.allowed = True
        self.assertEqual(self.advance()['end_reason'],'controller_fault')
        self.restored()

    def test_sleep_handoff(self):
        self.start()
        self.assertTrue(c.park(self.x,True)['parked'])
        self.restored()

    def test_unowned_margin_blocks_start(self):
        self.io.mem[0x7a] = 7
        self.assertFalse(self.x.tick()['original'])
        with self.assertRaises(ValueError):
            self.x.start(quiet())
        self.assertEqual(self.io.log, [])

    def test_recheck_after_journal_write(self):
        save = self.io.save
        def warm(record):
            save(record)
            if record and record.get('kind') == hw.MARGIN_KIND:
                self.io.mem[0x68] = 51
        self.io.save = warm
        self.x.request(self.cmd, True)
        self.assertFalse(self.advance(seconds=3)['return_43'])
        self.assertEqual(self.io.mem[0x7a], 10)
        self.assertEqual(self.io.saved()['kind'], 'apply')
        self.x.restore()
        self.restored()

    def test_late_reset_preserves_record(self):
        self.start()
        def late_reset(delay):
            if delay == 1:
                self.io.mem[0x7a] = 7
        self.wait.side_effect = late_reset
        with self.assertRaises(ValueError):
            self.x.restore()
        self.assertFalse(self.turbo.enabled())
        self.assertEqual(self.io.saved()['kind'], hw.MARGIN_KIND)
        self.wait.side_effect = None
        self.session().restore()
        self.restored()

    def test_interrupted_process_real_journal(self):
        # SIGKILL the actual helper logic on either side of both margin
        # writes. Use a private file, never the machine's EC or boot switch.
        import os
        import signal
        import tempfile
        from pathlib import Path

        class FileBoard(hw.Hardware):
            def __init__(self, root, boundary=None):
                self.marker = root/'restore.json'
                self.page = root/'controller'
                self.boundary = boundary

            def get(self, addr, n=1):
                return self.page.read_bytes()[addr:addr+n]

            get_once = get

            def verify_gate(self):
                pass

            def _write_byte(self, addr, value):
                if self.boundary == (addr, value, 'before'):
                    os.kill(os.getpid(), signal.SIGKILL)
                with self.page.open('r+b', buffering=0) as stream:
                    stream.seek(addr)
                    stream.write(bytes([value]))
                if self.boundary == (addr, value, 'after'):
                    os.kill(os.getpid(), signal.SIGKILL)

        for value in (7,10):
            for side in ('before','after'):
                with self.subTest(value=value, side=side), tempfile.TemporaryDirectory() as tmp, \
                        patch.object(hw,'STATE',Path(tmp)):
                    io = FileBoard(Path(tmp))
                    io.page.write_bytes(self.io.mem)
                    turbo = hw.IntelTurbo()
                    turbo.boot = Path(tmp)/'boot'
                    turbo.boot.write_text('boot-id')
                    turbo.path = Path(tmp)/'no_turbo'
                    turbo.path.write_text('0')
                    pid = os.fork()
                    if pid == 0:
                        try:
                            io.boundary = (0x7a, value, side)
                            child = c.Controller(io, lambda: self.t, turbo=turbo)
                            child.request(self.cmd,True)
                            for self.t in range(1,5):
                                child.tick()
                            child.restore()
                        except BaseException:
                            import traceback
                            traceback.print_exc()
                        finally:
                            os._exit(3)
                    _, status = os.waitpid(pid,0)
                    self.assertEqual(os.waitstatus_to_exitcode(status), -signal.SIGKILL)
                    self.assertEqual(io.saved()['kind'],hw.MARGIN_KIND)
                    self.assertFalse(turbo.enabled())
                    new = c.Controller(io, turbo=turbo)
                    self.assertTrue(new.pending)
                    new.restore()
                    self.assertEqual(new.tables(),(c.CPU,c.GPU))
                    self.assertEqual(new.val(c.MODE),c.AUTO)
                    self.assertEqual(new.val(0x7a),10)
                    self.assertTrue(turbo.enabled())
                    self.assertIsNone(io.saved())
