import tempfile
import unittest
from unittest.mock import patch

from run_stats import LIMIT, RunHistory


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = tmp.name
        self.runs = RunHistory(self.base)

    def send(self, kind='apply', profile='Quiet · Fan stop', **changes):
        sample = dict(active=kind, cpu=36, gpu=33, cr=0, gr=0)
        sample.update(changes)
        self.runs.update(sample, profile)

    def test_entire_run_not_rolling_window(self):
        self.send(cpu=49, cr=2025)
        for _ in range(120):
            self.send(cpu=39, cr=1850, gr=2000)
        self.send(cpu=31, gpu=57, gr=3400)
        run = self.runs.current
        self.assertEqual(run.samples, 122)
        self.assertEqual(run.summary(0), '31–49 °C    ·    0–2,025 RPM')
        self.assertEqual(run.summary(1), '33–57 °C    ·    0–3,400 RPM')
        self.assertFalse(self.runs.path.exists())
        self.send('', cpu=70, cr=4400)
        self.assertIsNone(self.runs.current)
        self.assertEqual(RunHistory(self.base).completed, [run])
        self.assertEqual(run.ranges['cpu'], [31, 49])
        self.assertEqual(run.ranges['cr'], [0, 2025])

    def test_trials_applied_and_same_profile_twice(self):
        for kind in ('', 'calibrate', ''):
            self.send(kind, cpu=89)
        self.send('test', cr=2018)
        self.send('')
        self.send(cr=1850)
        self.send('')
        self.send(cr=1900)
        self.send('')
        self.send('boost', cr=5600)
        self.send('')
        self.assertEqual([r.ranges['cr'][1] for r in self.runs.completed],
                         [5600,1900,1850,2018])
        self.assertEqual([r.kind for r in self.runs.completed],
                         ['boost','apply','apply','test'])
        self.assertEqual(self.runs.completed[-1].ranges['cpu'],[36,36])

    def test_independent_invalid_sensors_and_record_name(self):
        self.send(profile='Focus', cpu=0, gpu=255, cr=99999, gr=-1)
        self.assertEqual(self.runs.current.ranges, {})
        self.send(profile='Edited preview',cpu=110,gpu=10,cr=1,gr=0)
        self.assertEqual(self.runs.current.profile, 'Focus')
        self.assertEqual(self.runs.current.summary(0),'110–110 °C    ·    — RPM')
        self.assertEqual(self.runs.current.summary(1),'10–10 °C    ·    0–0 RPM')

    def test_interruption_idempotent(self):
        self.send()
        self.runs.finish(interrupted=True)
        self.runs.finish()
        saved=RunHistory(self.base).completed
        self.assertEqual(len(saved),1)
        self.assertTrue(saved[0].interrupted)

    def test_bounded_newest_first(self):
        for i in range(LIMIT+2):
            self.send(profile=str(i))
            self.send('')
        saved=RunHistory(self.base).completed
        self.assertEqual(len(saved),LIMIT)
        self.assertEqual((saved[0].profile,saved[-1].profile),(str(LIMIT+1),'2'))

    def test_write_error_retains_data(self):
        self.send()
        with patch('run_stats.atomic_text',side_effect=OSError('full')):
            self.send('')
        self.assertTrue(self.runs.error)
        self.assertEqual(len(self.runs.completed),1)

    def test_bad_history_preserved(self):
        path=self.runs.path
        path.parent.mkdir(parents=True)
        for invalid in ('[{}]', '{"run":5}', 'oops'):
            path.write_text(invalid)
            self.runs=RunHistory(self.base)
            self.send()
            self.send('')
            self.assertTrue(self.runs.error)
            self.assertEqual(path.read_text(),invalid)

    def test_trace_bounded_and_roundtrip(self):
        from run_stats import TRACE_LIMIT
        self.send(cpu=70, cr=3400)
        for _ in range(TRACE_LIMIT):
            self.send(cpu=52, intel=54, cr=2411, quiet_floor=31)
        self.send('')
        run=RunHistory(self.base).completed[0]
        self.assertEqual(run.ranges['cpu'],[52,70])
        self.assertEqual(len(run.trace),TRACE_LIMIT)
        self.assertEqual(run.trace[-1][1:], [52,54,2411,33,0,31])
        self.assertEqual(len(run.trace_text().splitlines()),TRACE_LIMIT)

    def test_trace_unavailable_and_legacy(self):
        import json
        self.send(intel=None,cr=0,quiet_floor=0)
        self.send(intel=255,cr=1850,quiet_floor=31)
        self.send('')
        path=self.runs.path
        run=RunHistory(self.base).completed[0]
        self.assertEqual(run.trace_text().splitlines()[0].split()[2:4],['—','1850'])
        self.assertEqual(run.trace[0][-1],0)
        data=json.loads(path.read_text())
        data[0].pop('trace')
        path.write_text(json.dumps(data))
        loaded=RunHistory(self.base)
        self.assertFalse(loaded.error)
        self.assertEqual(loaded.completed[0].trace,[])
        self.assertEqual(loaded.completed[0].ranges,run.ranges)

    def test_malformed_trace_does_not_replace_history(self):
        import json
        self.send()
        self.send('')
        path=self.runs.path
        data=json.loads(path.read_text())
        data[0]['trace']=[[0,'xx',None,0,30,0,0]]
        path.write_text(json.dumps(data))
        self.assertFalse(RunHistory(self.base).writable)

    def test_package_detection_is_optional_and_specific(self):
        from run_stats import IntelPackage
        from pathlib import Path
        root=Path(self.base)
        self.assertIsNone(IntelPackage(root).read())
        for n,name in enumerate(('acpitz','coretemp')):
            chip=root/f'hwmon{n}'
            chip.mkdir()
            (chip/'name').write_text(name+'\n')
            (chip/'temp1_label').write_text('Core 0')
            (chip/'temp1_input').write_text('68000')
            (chip/'temp2_label').write_text('Package id 0\n')
            (chip/'temp2_input').write_text('36000' if n else '70000')
        sensor=IntelPackage(root)
        self.assertEqual(sensor.read(),36)
        (chip/'temp2_input').write_text('52000')
        self.assertEqual(sensor.read(),52)
        (chip/'temp2_input').write_text('unavailable')
        self.assertIsNone(sensor.read())
        (chip/'temp2_input').unlink()
        self.assertIsNone(IntelPackage(root).read())
