"""Faults in the disposable GL63 model. No device, privilege or root service."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rehearse_margin_recovery import (
    ADV, AUTO, FLAGS, MARGIN, MODE, RESTORE, STEPS, baseline, config, load,
    load_image, record, rehearse, save, snapshot, worker,
)
from verify_fan_hysteresis import trace


class Supervisor:
    def __init__(self):
        self.stages = []

    def send(self, stage):
        self.stages.append(stage)

    def recv(self):
        return 'continue'


@unittest.skipUnless(os.environ.get('DRAGONBREATH_TEST_ROM'), 'external MSI image not supplied')
class InterruptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rom = load_image(Path(os.environ['DRAGONBREATH_TEST_ROM']))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stock = baseline(self.rom)
        self.changed = {**self.stock, MODE: ADV, MARGIN: 7}
        save(self.root, 'model', self.changed)
        save(self.root, 'intent', record(self.rom))
        save(self.root, 'gate', True)

    def run_worker(self, recovering=True):
        supervisor = Supervisor()
        worker(self.rom, self.root, recovering, supervisor)
        return supervisor.stages

    def test_flag_initialization(self):
        self.assertEqual(self.stock[FLAGS], 6)
        for flags in range(256):
            for first, second in ((0, 0), (100, 0), (0, 95), (100, 95)):
                state = {FLAGS: flags, 0xf433: 0, 0xf470: first, 0xf479: second}
                result, _ = trace(self.rom, state, 0x530f, 0x533c)
                expected = (flags & ~6) | (2 if first else 0) | (4 if second else 0)
                self.assertEqual(result[FLAGS], expected)

    def test_external_flags_preserved(self):
        for flags in (0, 2, 4, 0x86):
            altered = {**self.changed, FLAGS: flags}
            save(self.root, 'model', altered)
            with self.assertRaises(ValueError):
                self.run_worker()
            self.assertEqual(snapshot(self.root), altered)
            self.assertTrue((self.root/'intent').exists())

    def test_real_process_interruptions(self):
        rehearse(self.rom)
        for stage in STEPS:
            with self.subTest(trial=stage):
                rehearse(self.rom, trial_stop=stage)
        for stage in RESTORE:
            with self.subTest(recovery=stage):
                rehearse(self.rom, recovery_stop=stage)

    def test_automatic_does_not_imply_restored(self):
        save(self.root, 'model', {**self.changed, MODE: AUTO})
        stages = self.run_worker()
        self.assertIn('original', stages)
        self.assertNotIn('open_auto', stages)
        self.assertEqual(config(snapshot(self.root)), config(self.stock))
        self.assertFalse((self.root/'intent').exists())
        self.assertEqual(self.run_worker(), [])

    def test_external_change_keeps_record(self):
        for address in (MODE, MARGIN, MARGIN+1, 0xf46a, 0xf472, 0xf482, 0xf48a, 0xf492):
            with self.subTest(address=address):
                altered = {**self.changed, address: 99}
                save(self.root, 'model', altered)
                with self.assertRaises(ValueError):
                    self.run_worker()
                self.assertEqual(snapshot(self.root), altered)
                self.assertTrue((self.root/'intent').exists())
                self.assertIs(load(self.root, 'gate'), False)

    def test_missing_or_corrupted_record(self):
        path = self.root/'intent'
        for data in (None, '{', '{}', '{"schema":1}'):
            if data is None:
                path.unlink()
            else:
                path.write_text(data)
            with self.assertRaises(ValueError):
                self.run_worker()
            self.assertEqual(snapshot(self.root), self.changed)
            self.assertIs(load(self.root, 'gate'), False)
            if data is not None:
                self.assertEqual(path.read_text(), data)

    def test_pending_record_prevents_new_trial(self):
        save(self.root, 'model', self.stock)
        save(self.root, 'gate', False)
        with self.assertRaisesRegex(ValueError, 'pending recovery'):
            self.run_worker(False)
        self.assertEqual(snapshot(self.root), self.stock)
