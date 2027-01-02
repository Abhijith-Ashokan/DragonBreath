"""Synthetic recordings and optional stock-image recovery checks."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from compare_fan_margins import compare, summarize
from replay_hysteresis import FIELDS, Reading
from verify_fan_hysteresis import load_image
from verify_margin_recovery import verify_recovery


def sample(i, temp, output=40, floor=31, gpu=39):
    return Reading(('run', 'apply', 'Balanced'), i, 1000*i, temp, floor, output, gpu)


class MarginTests(unittest.TestCase):
    def test_intermediate_temperatures_carry_state(self):
        rows = compare([sample(1, 44), sample(2, 49), sample(3, 50),
                        sample(4, 43), sample(5, 46)])
        self.assertEqual(rows[10]['different'], 0)
        self.assertEqual(rows[7]['quiet'], 1)
        self.assertEqual(rows[7]['rises'], 0)
        self.assertEqual(rows[6]['quiet'], 3)
        self.assertEqual(rows[6]['rises'], 1)
        self.assertEqual(rows[6]['drops'], 2)

    def test_gap_and_minimum_break_segments(self):
        rows = compare([sample(1, 44), sample(2, 49), sample(5, 49),
                        sample(6, 44), sample(7, 44, floor=40), sample(8, 49),
                        sample(9, 50)])
        self.assertEqual(rows[6]['pairs'], 3)
        self.assertEqual(rows[6]['quiet'], 1)

    def test_gpu_override_and_missing_measurements(self):
        rows = compare([sample(1, 42, gpu=56), sample(2, 43, gpu=None),
                        sample(3, 45, gpu=57), sample(4, 41)])
        self.assertEqual(rows[6]['pairs'], 1)
        self.assertEqual(rows[6]['quiet'], 0)

    def test_repeated_export_rejected(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/'example.csv'
            path.write_text(','.join(FIELDS)+',ec_gpu_c\n'
                            'run,apply,Balanced,1,0,44,31,40,39\n'
                            'run,apply,Balanced,2,990,43,31,40,39\n')
            self.assertEqual(summarize([path])[6]['quiet'], 1)
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                summarize([path, path])

    def test_reject_wrong_image(self):
        with self.assertRaisesRegex(ValueError, 'identity'):
            verify_recovery(bytes(131072), 6)

    @unittest.skipUnless(os.environ.get('DRAGONBREATH_TEST_ROM'), 'external MSI image not supplied')
    def test_simulated_recovery(self):
        image = load_image(Path(os.environ['DRAGONBREATH_TEST_ROM']))
        for width in (6, 7):
            cases, alternatives = verify_recovery(image, width)
            self.assertEqual(cases, 5376)
            self.assertEqual([a[1][0] for a in alternatives], [10, 10])
