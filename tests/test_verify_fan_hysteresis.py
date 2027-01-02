"""No firmware required unless DRAGONBREATH_TEST_ROM is explicitly provided."""
import io
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from replay_hysteresis import FIELDS, Reading, StepStudy, read_csv, RETURN
from verify_fan_hysteresis import load_image, replay_capture, verify


class FirmwareTests(unittest.TestCase):
    def test_wrong_image_rejected(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)/'wrong.bin'
            path.write_bytes(bytes(131072))
            with self.assertRaises(ValueError):
                load_image(path)
            with self.assertRaises(ValueError):
                verify(path.read_bytes())

    def test_selector(self):
        for cpu, gpu, selected in [(40, None, 40), (42, 55, 42), (42, 56, 56),
                                   (58, 57, 58), (58, 58, 58), (58, 59, 59)]:
            p = Reading(('test', 'apply', 'Balanced'), 1, 0, cpu, 31, 31, gpu)
            self.assertEqual(p.control_temp, selected)

    def test_gpu_changes_extended_prediction(self):
        data = ','.join(FIELDS)+',ec_gpu_c\n'
        data += 'run,apply,Balanced,1,0,42,31,40,57\n'
        data += 'run,apply,Balanced,2,1000,42,31,47,57\n'
        study = StepStudy('apply')
        study.add(list(read_csv(io.StringIO(data))))
        self.assertEqual(study.groups['start'].errors, 0)
        self.assertEqual(study.groups['start'].changes, 1)

    @unittest.skipUnless(os.environ.get('DRAGONBREATH_TEST_ROM'), 'external MSI image not supplied')
    def test_actual_image(self):
        data = load_image(Path(os.environ['DRAGONBREATH_TEST_ROM']))
        up, down, speeds, margins, count, gpu_up, gpu_down = verify(data)
        self.assertEqual(up, (50, 57, 64, 71, 78, 85))
        self.assertEqual(down, (40, 49, 56, 63, 70, 77))
        self.assertEqual(down[:3], RETURN)
        self.assertEqual(speeds, (0, 40, 47, 54, 61, 68, 75))
        self.assertEqual(margins, (10, 8, 8, 8, 8, 8))
        self.assertEqual(gpu_up, (55, 60, 65, 70, 75, 80))
        self.assertEqual(gpu_down, (45, 53, 58, 63, 68, 73))
        self.assertEqual(count, 5376)

    @unittest.skipUnless(os.environ.get('DRAGONBREATH_TEST_ROM'), 'external MSI image not supplied')
    def test_capture_and_reset(self):
        data = load_image(Path(os.environ['DRAGONBREATH_TEST_ROM']))
        with TemporaryDirectory() as directory:
            path = Path(directory)/'trace.csv'
            header = ','.join(FIELDS)+',ec_gpu_c\n'
            rows = [(1, 44, 40), (2, 40, 40), (3, 50, 31), (4, 49, 40),
                    (6, 40, 40), (7, 44, 40)]
            path.write_text(header + ''.join(
                f'run,apply,Balanced,{i},{i*1000},{temp},31,{speed},39\n'
                for i, temp, speed in rows))
            self.assertEqual(replay_capture(data, path),
                             dict(unique=2, ambiguous=1, missed=1, skipped=1))
            path.write_text(header + 'run,apply,Balanced,1,0,42,31,40,\n'
                            + 'run,apply,Balanced,2,1000,43,31,40,39\n')
            self.assertEqual(replay_capture(data, path)['skipped'], 1)


if __name__ == '__main__':
    unittest.main()
